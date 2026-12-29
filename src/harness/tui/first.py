"""The first run in a terminal (the-harness, the-harness setup, the-harness model): what on this
computer can be the agent's model, a call with the one chosen, and it is kept, then the first
agent (onboarding.py, new_agent.py: the steps, the names and the sentences are those of the
app's page). Everything else keeps its default and is changed later.

It asks only what must be asked: which source (one that was found is one Enter away), a
key when a provider is added by hand, and, where no login item exists yet, whether the
agent goes on after a restart. The lines it leaves in the terminal say what was
chosen; the lists and the waiting line are erased once answered.
"""

import asyncio
import shutil
import threading
import time
from pathlib import Path

from prompt_toolkit import print_formatted_text, prompt
from prompt_toolkit.application import Application
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.styles import Style

from .. import onboarding, providers
from ..problems import Problem, explain
from ..words import WORDS, word
from .new_agent import new_agent, unmade
from .settings import _model_label, lang_of, t

STYLE = Style.from_dict({"title": "bold", "pick": "bold reverse", "dim": "#8a8a8a", "ok": "#5faf5f", "bad": "#d75f5f",
                         "key": "bold"})
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
ADD_KEY, MORE = "add a key", "more agents"
# What can be used as it is comes first.
STATES = ("ready", "installed", "checking", "not signed in", "not installed")


def language(directory) -> str:
    """The language of the settings there, else of the computer."""
    from ..settings import Settings

    try:
        return lang_of(Settings(directory).get())
    except (OSError, ValueError):
        return lang_of(None)


def say(*parts) -> None:
    """Print styled parts: (style, text) pairs, or plain strings."""
    print_formatted_text(FormattedText([part if isinstance(part, tuple) else ("", part) for part in parts]),
                         style=STYLE)


def select(title: str, rows: list, lang: str = "en", *, default: int = 0, leave: str = "", search: bool = False) -> int | None:
    """One of `rows` ("name\\tits state") picked with the arrows and Enter: its index, or
    None when left with Esc or Ctrl+C (`leave`: what that does). A short list also takes a row's number; with `search`
    (a long list) typing narrows it instead. As many rows as the terminal has room for are
    shown, around the one chosen. The list is erased once answered."""
    state = {"at": max(0, min(default, len(rows) - 1)), "query": ""}

    def shown():
        words = state["query"].lower().split()
        return [index for index, row in enumerate(rows) if all(word in row.lower() for word in words)]

    def text():
        found = shown()
        state["at"] = min(state["at"], max(len(found) - 1, 0))
        room = max(3, min(12, shutil.get_terminal_size().lines - 5))
        first = max(0, min(state["at"] - room // 2, len(found) - room))
        out = [("class:title", title), ("", "\n")]
        if search:
            out += [("class:dim", t("  搜索：", "  Search: ", lang)), ("", state["query"]), ("class:dim", "▏"), ("", "\n")]
        if first:
            out += [("class:dim", t(f"  ↑ 还有 {first} 个", f"  ↑ {first} more", lang)), ("", "\n")]
        for place in range(first, min(first + room, len(found))):
            name, _, about = rows[found[place]].partition("\t")
            here = place == state["at"]
            mark = name if search else f"{found[place] + 1}. {name}"
            out += [("class:pick" if here else "", f"{'❯' if here else ' '} {mark} "),
                    ("class:dim", f"  {about}" if about else ""), ("", "\n")]
        if not found:
            out += [("class:dim", t("  没有匹配的", "  Nothing matches", lang)), ("", "\n")]
        if len(found) > first + room:
            out += [("class:dim", t(f"  ↓ 还有 {len(found) - first - room} 个", f"  ↓ {len(found) - first - room} more", lang)), ("", "\n")]
        out += [("class:dim", "  " + " · ".join([t("↑↓ 选择 · Enter 确定", "↑↓ move · Enter choose", lang), *([t("输入搜索", "type to search", lang)] if search else []),
                                                 leave or t("Esc 离开", "Esc leave", lang)]))]
        return out

    keys = KeyBindings()

    def move(by):
        state["at"] = (state["at"] + by) % max(len(shown()), 1)

    @keys.add("up")
    @keys.add("c-p")
    def _(event):
        move(-1)

    @keys.add("down")
    @keys.add("c-n")
    @keys.add("tab")
    def _(event):
        move(1)

    if search:
        @keys.add("<any>")
        def _(event):
            if event.data.isprintable():
                state["query"] += event.data
                state["at"] = 0

        @keys.add("backspace")
        def _(event):
            state["query"] = state["query"][:-1]
            state["at"] = 0
    else:
        for digit in "123456789"[:len(rows)]:
            @keys.add(digit)
            def _(event, digit=digit):
                state["at"] = int(digit) - 1

    @keys.add("enter")
    def _(event):
        found = shown()
        if found:
            event.app.exit(result=found[state["at"]])

    @keys.add("escape", eager=True)
    @keys.add("c-c")
    @keys.add("c-d")
    def _(event):
        event.app.exit(result=None)

    app = Application(layout=Layout(Window(FormattedTextControl(text), wrap_lines=True)), key_bindings=keys,
                      full_screen=False, erase_when_done=True, style=STYLE)
    # Esc alone is told from the start of an arrow key's sequence at once, as in the chat.
    app.timeoutlen, app.ttimeoutlen = 0.3, 0.05
    return app.run()


def wait(text: str, lang: str, function):
    """What `function()` returns, run on a thread while a line shows that it runs and for
    how long. Its exception is raised here; Ctrl+C stops waiting (KeyboardInterrupt)."""
    box, began = {}, time.monotonic()

    def line():
        seconds = time.monotonic() - began
        return [("class:dim", f"{SPINNER[int(seconds * 10) % len(SPINNER)]} {text}  {seconds:.0f} s · {t('Ctrl+C 停止', 'Ctrl+C stop', lang)}")]

    keys = KeyBindings()

    @keys.add("c-c")
    def _(event):
        event.app.exit(result=False)

    app = Application(layout=Layout(Window(FormattedTextControl(line), height=1)), key_bindings=keys,
                      full_screen=False, erase_when_done=True, style=STYLE, refresh_interval=0.1)

    def work():
        try:
            box["result"] = function()
        except BaseException as error:  # noqa: BLE001 - raised again by the caller's thread
            box["error"] = error
        loop = getattr(app, "loop", None)
        if loop is not None and app.is_running:
            loop.call_soon_threadsafe(lambda: app.is_running and app.exit(result=True))

    def begin():
        threading.Thread(target=work, daemon=True).start()

    if app.run(pre_run=begin) is False:
        raise KeyboardInterrupt
    if "error" in box:
        raise box["error"]
    return box.get("result")


def failed(why: str, then: str = "") -> None:
    say(("class:bad", f"✗ {why}"))
    if then:
        say(("class:dim", f"  {then}"))


def trouble(error, choice: dict, lang: str) -> tuple[str, str]:
    """Why a source is not there to be used, and what to do, by the code of the failure, as the app says it. What an agent has a
    button for there is its command here."""
    code, agent = explain(error).code, providers.AGENTS.get(choice["provider"].removeprefix("acp:"))
    code = code if code in WORDS["source failed"] else "failed"
    then = word("source next", code, lang)
    if agent and code == "agent_missing":
        then = agent.install
    elif agent and code == "not_signed_in":
        then = t(f"运行 {agent.executable} 登录，再试一次", f"Run {agent.executable} and sign in, then try again", lang)
    return word("source failed", code, lang, name=choice.get("account") or choice["name"]), then


def agent_state(agent: dict) -> str:
    if not agent.get("installed", True):
        return "not installed"
    return {True: "ready", False: "not signed in"}.get(agent.get("signed_in"), "checking" if agent.get("checking") else "installed")


def source_rows(found: dict, lang: str = "en") -> tuple[list, list]:
    """The list of the first question: (rows, choices), a choice being a source of
    onboarding.found, ADD_KEY or MORE. What can be used as it is comes first; then the agents
    that are not signed in or not here, a key typed by hand and the rest of the ACP Registry."""
    given = [(agent, agent.get("account") or agent["name"], agent["name"] if agent.get("account") not in (None, agent["name"]) else "", agent_state(agent)) for agent in found["agents"]]
    given += [(key, key["name"], f"API Key · {key['key_env']}", "ready") for key in found["keys"]]
    given += [(local, local["model"], local["name"], "ready") for local in found["local"][:3]]
    given.sort(key=lambda one: STATES.index(one[3]))
    return ([f"{title}\t{' · '.join(part for part in (about, word('source', state, lang)) if part)}" for _, title, about, state in given] + ["API Key", t("更多", "More", lang)],
            [one[0] for one in given] + [ADD_KEY, MORE])


def ask_agent(lang: str) -> dict | None:
    """An agent of the ACP Registry: the choice, or None when left."""
    try:
        listed = wait(word("source doing", "reading", lang), lang, onboarding.more_agents)
    except KeyboardInterrupt:
        return None
    except Exception:  # noqa: BLE001 - said, then the list again
        failed(word("source failed", "network", lang, name=t("外部 Agent 目录", "the list of external agents", lang)), word("source next", "network", lang))
        return None
    picked = select(t("更多", "More", lang), [agent["name"] for agent in listed], lang, leave=t("Esc 返回", "Esc back", lang), search=True)
    return None if picked is None else listed[picked]


def ask_key(directory, lang: str = "en") -> tuple[dict, str] | None:
    """A provider added by hand: (choice, key), or None when left.
    Asks Provider -> Base URL (if needed) -> API Key -> live searchable model list
    (falling back to manual model ID input when the endpoint lists none)."""
    back = t("Esc 返回", "Esc back", lang)
    listed = list(providers.PROVIDERS.values())
    picked = select(t("提供方", "Provider", lang), [provider.name for provider in listed], lang, leave=back)
    if picked is None:
        return None
    provider = listed[picked]
    suggested = providers.DEFAULT["model"] if provider.id == providers.DEFAULT["provider"] else ""
    try:
        base_url = prompt(f"  {t('接口地址', 'Base URL', lang)}: ", placeholder=FormattedText([("#8a8a8a", "https://…/v1")])).strip() if provider.base_url is None and \
            provider.backend != "openrouter" else None
        page = f"  {t('获取 Key', 'Get a key', lang)}  {provider.key_page}\n" if provider.key_page else ""
        hint = provider.key_like if providers.requires_key(provider.id) else t("选填", "Optional", lang)
        key = prompt(f"{page}  API Key: ", is_password=True, placeholder=FormattedText([("#8a8a8a", hint)])).strip() if provider.key_env else ""
    except (KeyboardInterrupt, EOFError):
        return None
    try:
        rows = wait(word("source doing", "reading", lang), lang, lambda: providers.catalog(Path(directory), provider.id, base_url=base_url, key=key or None)) or []
    except KeyboardInterrupt:
        return None
    except Exception:  # noqa: BLE001 - fall back to manual model ID entry
        rows = []
    model = ""
    if rows:
        labels = [f"{row.get('name') or row['id']}\t{row['id']}" for row in rows] + [t("输入模型 ID…", "Enter a model ID…", lang)]
        chosen = select(t("模型", "Model", lang), labels, lang, default=next((i for i, row in enumerate(rows) if row["id"] == suggested), 0), leave=back, search=True)
        if chosen is None:
            return None
        if chosen < len(rows):
            model = rows[chosen]["id"]
    if not model:
        try:
            model = prompt(f"  {t('模型 ID', 'Model ID', lang)}{f' [{suggested}]' if suggested else ''}: ").strip() or suggested
        except (KeyboardInterrupt, EOFError):
            return None
    return {"kind": "key", "provider": provider.id, "name": provider.name, "model": model, "base_url": base_url}, key


def model_step(directory) -> dict | None:
    """Choose the model's source, connect to it once, keep it: the entry kept, or None when left."""
    lang = language(directory)
    while True:
        try:
            found = wait(word("source doing", "reading", lang), lang, lambda: onboarding.found(directory))
        except KeyboardInterrupt:
            return None
        rows, choices = source_rows(found, lang)
        picked = select(t("选择模型", "Choose a model", lang), rows, lang)
        if picked is None:
            return None
        choice, key = choices[picked], None
        if choice == MORE:
            choice = ask_agent(lang)
        elif choice == ADD_KEY:
            choice, key = ask_key(directory, lang) or (None, None)
        if choice is None:
            continue
        try:
            entry = connect(directory, choice, key, lang)
        except KeyboardInterrupt:
            continue
        except Exception as error:  # noqa: BLE001 - said, then the list again
            failed(*trouble(error, choice, lang))
            continue
        if entry is None:
            continue
        entry = model_question(directory, entry, choice, lang)
        say(("class:ok", "✓ "), _model_label(onboarding.named([entry])[0], lang))
        return entry


def connect(directory, choice: dict, key: str | None, lang: str) -> dict | None:
    """What the source needs next, until it answers: installed, signed in to, called once. Its entry, which is kept then, or None when left."""
    name, agent = choice.get("account") or choice["name"], choice.get("kind") == "agent"
    if agent and not choice.get("installed", True) and choice.get("standalone"):
        wait(word("source doing", "installing", lang, name=name), lang, lambda: onboarding.prepare_agent(choice["provider"], lambda message: None))
    if agent and choice.get("signed_in") is False and not sign_in_here(choice, lang):
        return None

    def answers():
        onboarding.tryout(directory, choice, key)
        return onboarding.choose(directory, choice, key)

    connecting = word("source doing", "connecting", lang, name=name)
    try:
        return wait(connecting, lang, answers)
    except Problem as problem:  # it says itself that it is not signed in: that, then again
        if not agent or choice.get("signed_in") is False or problem.code != "not_signed_in":
            raise
        return wait(connecting, lang, answers) if sign_in_here(choice, lang) else None


def sign_in_here(choice: dict, lang: str) -> bool:
    """Signs in to an agent through itself, in one of the ways it offers (it opens a page in the browser): whether it was gone through."""
    ways = wait(word("source doing", "opening", lang), lang, lambda: onboarding.sign_in(choice["provider"]))
    if not ways:
        raise Problem("the agent offers no way to sign in", code="not_signed_in")
    picked = 0 if len(ways) == 1 else select(t("登录", "Sign in", lang), [way["name"] for way in ways], lang, leave=t("Esc 返回", "Esc back", lang))
    if picked is None:
        return False
    try:
        wait(word("source doing", "signing in", lang), lang, lambda: onboarding.sign_in(choice["provider"], ways[picked]["id"]))
    except KeyboardInterrupt:
        onboarding.stop_sign_in(choice["provider"])
        raise
    return True


def model_question(directory, entry: dict, choice: dict, lang: str) -> dict:
    """Which of the source's models: asked of an agent, which offers a handful (a provider's
    model was named when its key was given). Enter keeps the one the agent is set to; another
    one is kept in its place. The entry in use after it."""
    if not providers.is_agent(entry["provider"]):
        return entry
    try:
        listed = onboarding.offered(directory, entry["provider"])["models"]
    except Exception:  # noqa: BLE001 - the model it is set to stays
        return entry
    if len(listed) < 2:
        return entry
    at = next((index for index, row in enumerate(listed) if row["id"] == entry["model"]), 0)
    picked = select(t("模型", "Model", lang), [f"{row['name']}\t{row['id'] if row['id'] != row['name'] else ''}" for row in listed], lang, default=at, search=len(listed) > 9,
                    leave=t("Esc 不换", "Esc keep", lang))
    if picked is None or picked == at:
        return entry
    another = {"provider": entry["provider"], "model": listed[picked]["id"]}
    try:
        return wait(word("source doing", "connecting", lang, name=listed[picked]["name"]), lang, lambda: onboarding.choose(directory, another))
    except KeyboardInterrupt:
        return entry
    except Exception as error:  # noqa: BLE001 - said; the first one stays
        failed(*trouble(error, choice, lang))
        return entry


def background_step(lang: str) -> None:
    """Where no login item exists yet: whether the agent goes on after a restart. The system's
    login item is the one truth of it, so one that exists (the desktop app's installer made it)
    is not asked about again."""
    from ..host import login

    try:
        if login.status().get("on"):
            return
    except (OSError, RuntimeError, ValueError):
        return
    asked = word("new agent", "keep working", lang)
    if select(asked, [t("是", "Yes", lang), t("否", "No", lang)], lang, leave=t("Esc 否", "Esc no", lang)) != 0:
        return
    try:
        login.install()
        say(("class:ok", "✓ "), asked)
    except (OSError, RuntimeError, ValueError):
        failed(t("没有设成开机后继续工作", "It will not keep working after a restart", lang), t("运行 the-harness host install 再试一次", "Run the-harness host install to try again", lang))


def agent_step(lang: str) -> bool:
    """The first agent of this computer, made as every other is (new_agent.py). Whether there is one at the end; a computer that has an agent is asked nothing."""
    from ..extensions import first
    from ..host import Host

    if first("elsewhere") is None:  # without the package of the agent
        return True
    why = "unreachable"
    try:
        host = wait(word("source doing", "connecting", lang, name="The Harness"), lang, lambda: Host.connect(log=lambda message: None))
        why = "not created"
        if host.get("/api/agent/identities"):
            return True
        made = asyncio.run(new_agent(host, lang))
    except KeyboardInterrupt:
        return False
    except Exception as error:  # noqa: BLE001 - said; the chat asks for one again
        failed(unmade(error, why, lang))
        return False
    if made is None:
        return False
    say(("class:ok", "✓ "), word("new agent", "created", lang, name=made["name"]))
    return True


def run(directory, *, version: str = "", only_model: bool = False) -> bool:
    """Go through the first run in this terminal: the model, then the agent, then the background. Whether there
    is what a chat needs at its end (False: the user left)."""
    lang = language(directory)
    if not only_model:
        say(("class:title", f"The Harness {version}".rstrip()))
        say("")
    entry = model_step(directory)
    if entry is None:
        say(("class:dim", t("未更改", "Nothing changed", lang)))
        return False
    if only_model:
        return True
    onboarding.done(directory)
    if not agent_step(lang):
        return False
    background_step(lang)
    say("")
    for line in onboarding.next_steps(lang):
        say(("class:dim", line))
    say("")
    return True
