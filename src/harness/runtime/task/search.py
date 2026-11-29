"""Web search providers for `search()` (skills/web_search, runtime.search).

All providers use Python 3.11 standard-library HTTP (or the existing OpenRouter model
role when configured with `runtime.search = {"model": ...}`):

- ``auto`` (default in app conversations): uses a user-provided search API key when
  present (``TAVILY_API_KEY`` -> ``BRAVE_API_KEY`` -> ``EXA_API_KEY``), and otherwise
  falls back to Exa's public Streamable-HTTP MCP endpoint (``https://mcp.exa.ai/mcp``,
  matching OpenCode's zero-config websearch).
- ``exa``: Exa MCP ``web_search_exa`` (uses ``EXA_API_KEY`` when set, keyless otherwise).
- ``tavily``: Tavily REST search API (requires ``TAVILY_API_KEY``).
- ``brave``: Brave Web Search REST API (requires ``BRAVE_API_KEY``).
- ``openrouter``: OpenRouter chat completion with the ``web`` plugin (requires ``model``).
- ``off``: disabled (never advertised to the model when capability-gated).

API keys are resolved at call time from the environment (or an optional host secret
lookup) and are never persisted into task configs, snapshots, or traces.
"""

from collections.abc import Callable, Mapping
import json
import os
import re
import urllib.parse
import urllib.request

from harness import __version__

PROVIDERS = ("auto", "exa", "tavily", "brave", "openrouter", "off")
EXA_MCP_URL = "https://mcp.exa.ai/mcp"
TAVILY_URL = "https://api.tavily.com/search"
BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"
DEFAULT_TIMEOUT = 25.0
TEXT_LIMIT = 2000
FALLBACK_TEXT_LIMIT = 4000

SEARCHER = ("Search the web for the user's query and answer in one brief paragraph citing the "
            "most relevant sources.")

_KEY_ENVS = {
    "tavily": "TAVILY_API_KEY",
    "brave": "BRAVE_API_KEY",
    "exa": "EXA_API_KEY",
}
_AUTO_KEY_ORDER = ("tavily", "brave", "exa")


def is_enabled(config) -> bool:
    """Whether `runtime.search` enables web search for a conversation."""
    if not config:
        return False
    if isinstance(config, str):
        return config.strip().lower() not in ("", "off", "none", "false")
    if isinstance(config, Mapping):
        provider = str(config.get("provider") or "").strip().lower()
        if provider == "off":
            return False
        if provider:
            return provider in PROVIDERS
        return bool(config.get("model"))
    return False


def _lookup_key(env_name: str, *, environ: Mapping[str, str] | None = None,
                secret: Callable[[str], str | None] | None = None) -> str:
    env = os.environ if environ is None else environ
    value = str(env.get(env_name) or "").strip()
    if value:
        return value
    if callable(secret):
        found = secret(env_name)
        if found:
            return str(found).strip()
    return ""


def resolve_provider(config, *, environ: Mapping[str, str] | None = None,
                     secret: Callable[[str], str | None] | None = None) -> tuple[str, dict] | None:
    """Resolve `runtime.search` to ``(provider, options)`` or ``None`` when disabled."""
    if not is_enabled(config):
        return None
    if isinstance(config, str):
        raw = {"provider": config.strip().lower()}
    else:
        raw = dict(config)
    provider = str(raw.get("provider") or "").strip().lower()
    if not provider:
        provider = "openrouter" if raw.get("model") else "auto"
    if provider == "off":
        return None
    if provider not in PROVIDERS:
        raise ValueError(f"unknown search provider {provider!r}; expected one of {', '.join(PROVIDERS)}")
    if provider == "auto":
        for candidate in _AUTO_KEY_ORDER:
            if _lookup_key(_KEY_ENVS[candidate], environ=environ, secret=secret):
                return candidate, raw
        return "exa", raw
    return provider, raw


def _open(request: urllib.request.Request, timeout: float, opener=None):
    return opener(request, timeout=timeout) if opener is not None else urllib.request.urlopen(request, timeout=timeout)


def _headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    return {"User-Agent": f"the-harness/{__version__}", **(extra or {})}


def _dedupe(items: list[dict], count: int) -> list[dict]:
    out, seen = [], set()
    for item in items:
        title = str(item.get("title") or "").strip()
        url = str(item.get("url") or "").strip()
        text = str(item.get("text") or "").strip()[:TEXT_LIMIT]
        if url:
            if url in seen:
                continue
            seen.add(url)
        elif not title and not text:
            continue
        out.append({"title": title, "url": url, "text": text})
        if len(out) >= count:
            break
    return out


def _parse_mcp_payload(raw: str, content_type: str) -> dict:
    """Parse a Streamable-HTTP MCP response (JSON or SSE ``data:`` events)."""
    if "text/event-stream" in content_type or raw.lstrip().startswith(("event:", "data:")):
        payload = None
        for line in raw.splitlines():
            if line.startswith("data:"):
                data = line[5:].strip()
                if not data or data == "[DONE]":
                    continue
                try:
                    parsed = json.loads(data)
                except ValueError:
                    continue
                if isinstance(parsed, dict) and ("result" in parsed or "error" in parsed):
                    payload = parsed
        if payload is None:
            raise RuntimeError("Exa MCP search returned an empty event stream")
        return payload
    return json.loads(raw)


def _parse_exa_text(text: str, count: int) -> list[dict]:
    """Parse Exa ``web_search_exa`` text blocks into ``[{"title", "url", "text"}]``."""
    text = text.strip()
    if not text:
        return []
    blocks = re.split(r"(?m)(?=^Title:\s*)", text)
    items = []
    for block in blocks:
        block = block.strip()
        if not block.startswith("Title:"):
            continue
        title, url = "", ""
        body_lines = []
        in_body = False
        for line in block.splitlines():
            stripped = line.strip()
            if not in_body:
                if line.startswith("Title:"):
                    title = line[6:].strip()
                    continue
                if line.startswith("URL:"):
                    url = line[4:].strip()
                    continue
                if line.startswith(("Published:", "Author:", "Published Date:", "ID:")):
                    continue
                if line.startswith(("Highlights:", "Text:", "Summary:")):
                    in_body = True
                    rest = line.partition(":")[2].strip()
                    if rest:
                        body_lines.append(rest)
                    continue
                if not stripped or stripped == "---":
                    continue
                in_body = True
            if stripped == "---":
                continue
            body_lines.append(line)
        items.append({"title": title, "url": url, "text": "\n".join(body_lines).strip()})
    found = _dedupe(items, count)
    if found:
        return found
    return [{"title": "", "url": "", "text": text[:FALLBACK_TEXT_LIMIT]}]


def _search_exa(query: str, count: int, options: dict, *, api_key: str, opener=None) -> list[dict]:
    endpoint = str(options.get("url") or EXA_MCP_URL).strip()
    if api_key and "exaApiKey=" not in endpoint:
        sep = "&" if "?" in endpoint else "?"
        endpoint = f"{endpoint}{sep}exaApiKey={urllib.parse.quote(api_key, safe='')}"
    body = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "web_search_exa",
            "arguments": {"query": query, "numResults": count},
        },
    }).encode("utf-8")
    request = urllib.request.Request(
        endpoint,
        data=body,
        headers=_headers({
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }),
        method="POST",
    )
    timeout = float(options.get("timeout") or DEFAULT_TIMEOUT)
    with _open(request, timeout, opener) as response:
        content_type = (response.headers.get("Content-Type") or "").lower()
        raw = response.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
    payload = _parse_mcp_payload(raw, content_type)
    if isinstance(payload.get("error"), dict):
        raise RuntimeError(str(payload["error"].get("message") or payload["error"]))
    result = payload.get("result") or {}
    content = result.get("content") or []
    texts = [str(part.get("text") or "") for part in content if isinstance(part, dict) and part.get("type") == "text"]
    combined = "\n\n".join(part for part in texts if part.strip()).strip()
    if result.get("isError"):
        raise RuntimeError(combined or "Exa MCP search failed")
    return _parse_exa_text(combined, count)


def _search_tavily(query: str, count: int, options: dict, *, api_key: str, opener=None) -> list[dict]:
    if not api_key:
        raise ValueError("Tavily search requires TAVILY_API_KEY")
    endpoint = str(options.get("url") or TAVILY_URL).strip()
    body = json.dumps({
        "api_key": api_key,
        "query": query,
        "max_results": count,
        "include_answer": False,
    }).encode("utf-8")
    request = urllib.request.Request(
        endpoint,
        data=body,
        headers=_headers({"Content-Type": "application/json", "Accept": "application/json"}),
        method="POST",
    )
    timeout = float(options.get("timeout") or DEFAULT_TIMEOUT)
    with _open(request, timeout, opener) as response:
        payload = json.loads(response.read(2 * 1024 * 1024).decode("utf-8", errors="replace"))
    results = payload.get("results") or []
    return _dedupe([
        {"title": item.get("title"), "url": item.get("url"), "text": item.get("content") or item.get("snippet")}
        for item in results if isinstance(item, dict)
    ], count)


def _search_brave(query: str, count: int, options: dict, *, api_key: str, opener=None) -> list[dict]:
    if not api_key:
        raise ValueError("Brave search requires BRAVE_API_KEY")
    base = str(options.get("url") or BRAVE_URL).strip()
    sep = "&" if "?" in base else "?"
    url = f"{base}{sep}{urllib.parse.urlencode({'q': query, 'count': count})}"
    request = urllib.request.Request(
        url,
        headers=_headers({
            "Accept": "application/json",
            "X-Subscription-Token": api_key,
        }),
        method="GET",
    )
    timeout = float(options.get("timeout") or DEFAULT_TIMEOUT)
    with _open(request, timeout, opener) as response:
        payload = json.loads(response.read(2 * 1024 * 1024).decode("utf-8", errors="replace"))
    results = ((payload.get("web") or {}).get("results") or []) if isinstance(payload, dict) else []
    items = []
    for item in results:
        if not isinstance(item, dict):
            continue
        snippets = [item.get("description") or ""]
        extra = item.get("extra_snippets")
        if isinstance(extra, list):
            snippets.extend(str(s) for s in extra if s)
        items.append({"title": item.get("title"), "url": item.get("url"),
                      "text": "\n".join(s for s in snippets if s).strip()})
    return _dedupe(items, count)


def _search_openrouter(query: str, count: int, options: dict, *, ask_role) -> list[dict]:
    from harness.runtime.decision.model import ChatModel

    if not options.get("model"):
        raise ValueError("OpenRouter search requires runtime.search.model")
    if ask_role is None:
        raise RuntimeError("OpenRouter search requires a conversation role runner")
    plugin = {"id": "web", "max_results": count, **({"engine": options["engine"]} if options.get("engine") else {})}
    chat = ChatModel({
        "backend": "openrouter",
        "max_output_tokens": 512,
        **{key: value for key, value in options.items() if key not in ("engine", "provider")},
        "extra_body": {"plugins": [plugin]},
    })
    reply = ask_role("search", chat, SEARCHER, [{"role": "user", "content": [{"type": "input_text", "text": query}]}])
    items = []
    for item in reply.annotations:
        cited = item.get("url_citation") if isinstance(item, dict) and item.get("type") == "url_citation" else None
        if cited and cited.get("url"):
            items.append({"title": cited.get("title"), "url": cited["url"], "text": cited.get("content")})
    found = _dedupe(items, count)
    if not found and reply.text.strip():
        found = [{"title": "", "url": "", "text": reply.text.strip()[:FALLBACK_TEXT_LIMIT]}]
    return found


def web_search(config, query: str, count: int = 5, *, ask_role=None, environ: Mapping[str, str] | None = None,
               secret: Callable[[str], str | None] | None = None, opener=None) -> tuple[str, list[dict]]:
    """Run web search according to `runtime.search`, returning ``(provider, results)``."""
    query = " ".join(str(query or "").split())
    if not query:
        raise ValueError("search takes what to search for")
    count = max(1, min(10, int(count or 5)))
    resolved = resolve_provider(config, environ=environ, secret=secret)
    if resolved is None:
        raise ValueError("this conversation has no search (runtime.search is off); fetch(url) reads a "
                         "page whose address you know")
    provider, options = resolved
    if provider == "exa":
        api_key = _lookup_key(_KEY_ENVS["exa"], environ=environ, secret=secret)
        return provider, _search_exa(query, count, options, api_key=api_key, opener=opener)
    if provider == "tavily":
        api_key = _lookup_key(_KEY_ENVS["tavily"], environ=environ, secret=secret)
        return provider, _search_tavily(query, count, options, api_key=api_key, opener=opener)
    if provider == "brave":
        api_key = _lookup_key(_KEY_ENVS["brave"], environ=environ, secret=secret)
        return provider, _search_brave(query, count, options, api_key=api_key, opener=opener)
    if provider == "openrouter":
        return provider, _search_openrouter(query, count, options, ask_role=ask_role)
    raise ValueError(f"unsupported search provider {provider!r}")
