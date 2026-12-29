"""A new agent, chosen in the terminal: one list of what there is to choose, as `/api/agent/presets` says it, each with what is chosen. The first run, a chat that has no agent yet and /agent show it, and
it gives what was chosen to the route by which every frontend makes one."""

from __future__ import annotations

import asyncio
import contextlib

from prompt_toolkit.utils import get_cwidth

from ..problems import explain
from ..words import WORDS, word
from . import views
from .settings import _model_label, _pick_model, _resolve_model_entry, lang_of, t, tr

# What an agent of another product is called, by the `kind` that /api/app/elsewhere finds.
PRODUCTS = {"openclaw": "OpenClaw", "hermes": "Hermes"}


async def language(host) -> str:
    try:
        return lang_of(((await asyncio.to_thread(host.get, "/api/app/settings")) or {}).get("values"))
    except Exception:  # noqa: BLE001 - the language of the computer
        return lang_of(None)


def unmade(error, why: str, lang: str) -> str:
    """The sentence for a request that did not do it: the one the host has for the person, else by its code, else `why` ("new agent failed" in words.py)."""
    problem = explain(error)
    if problem.zh:
        return t(problem.zh, problem.reason, lang)
    code = "unreachable" if problem.code == "network" else problem.code
    return word("new agent failed", code if code in WORDS["new agent failed"] else why, lang)


def _clip(value, width: int = 48) -> str:
    """What was typed, in one line of a list. A character of Chinese takes two places in a terminal."""
    words = " ".join(str(value).split())
    if get_cwidth(words) <= width:
        return words
    while get_cwidth(words) >= width:
        words = words[:-1]
    return words + "…"


def _row(label: str, value) -> str:
    return f"{label}{' ' * max(26 - get_cwidth(label), 1)}{_clip(value)}".rstrip()


def _of(options, value, lang: str) -> str:
    return next((tr(one["label"], lang) for one in options if one["id"] == value), str(value))


class _Form:
    def __init__(self, host, lang: str, offered: dict, here: list) -> None:
        self.host, self.lang, self.offered, self.here = host, lang, offered, here
        self.chosen, self.persona, self.more = {}, {one["id"]: one["value"] for one in offered["persona"]}, False
        self.at, self.drafted, self.said, self.model = 0, "", "", ""

    def t(self, zh: str, en: str) -> str:
        return t(zh, en, self.lang)

    def word(self, name: str, /, **given) -> str:
        return word("new agent", name, self.lang, **given)

    async def _browse(self, title: str, rows: list[str], at: int, hint: str):
        """The row that is taken, None when left. What went wrong before is said over the rows once."""
        said, self.said = self.said, ""
        picked = await views.browse(title, rows, current=min(at, len(rows) - 1), top=[("class:error", f"✗ {said}")] if said else "", hint=hint)
        return picked and picked[1]

    async def _ask(self, label: str, value="", **how):
        return await views.ask(label, str(value or ""), hint=self.t("Enter 确定 · Esc 取消", "Enter keep · Esc cancel"), **how)

    async def _one(self, label: str, options, value, *, typed=False):
        """One of these by its id, or with `typed` what was typed; None when left."""
        labels = [tr(one["label"], self.lang) for one in options]
        at = next((index for index, one in enumerate(options) if one["id"] == value), 0)
        picked = await views.choose(label, labels, current=at, typed=typed, hint=self.t("↑↓ 选择 · Enter 确定 · Esc 取消", "↑↓ move · Enter choose · Esc cancel"))
        return options[picked]["id"] if isinstance(picked, int) else picked

    async def _some(self, one: dict) -> None:
        """Several of these, each put in and taken out with Enter."""
        found, at = list(self.persona[one["id"]]), 0
        while True:
            picked = await views.browse(tr(one["label"], self.lang), [f"{'✓' if option['id'] in found else ' '} {tr(option['label'], self.lang)}" for option in one["options"]], current=at,
                                        top=f"{len(found)} / {one['most']}", hint=self.t("↑↓ 移动 · Enter 选中或取消 · Esc 返回", "↑↓ move · Enter toggle · Esc back"))
            if picked is None:
                self.persona[one["id"]] = found
                return
            at = picked[1]
            id = one["options"][at]["id"]
            if id in found:
                found.remove(id)
            elif len(found) < one["most"]:
                found.append(id)

    def _drawn(self, one: dict) -> str:
        """What is chosen of one of the choices of a persona."""
        value = self.persona[one["id"]]
        return ", ".join(_of(one["options"], each, self.lang) for each in value) if one["kind"] == "some" else _of(one["options"], value, self.lang) if one["kind"] == "one" else value

    async def _write(self, field: dict) -> None:
        """Who it is, drafted from the choices that there are."""
        choices, at = self.offered["persona"], 0
        while True:
            at = await self._browse(tr(field["label"], self.lang), [*(_row(tr(one["label"], self.lang), self._drawn(one)) for one in choices), self.word("write")], at,
                                    self.t("↑↓ 移动 · Enter 更改 · Esc 返回", "↑↓ move · Enter change · Esc back"))
            if at is None:
                return
            if at < len(choices):
                one = choices[at]
                label = tr(one["label"], self.lang)
                if one["kind"] == "some":
                    await self._some(one)
                elif (value := await (self._one(label, one["options"], self.persona[one["id"]]) if one["kind"] == "one" else self._ask(label, self.persona[one["id"]]))) is not None:
                    self.persona[one["id"]] = value
                continue
            try:
                made = await asyncio.to_thread(self.host.post, "/api/agent/presets", {"action": "synthesize", "persona": self.persona, "name": self.chosen.get("name", ""), "lang": self.lang})
            except Exception as error:  # noqa: BLE001 - said; what was chosen stays
                self.said = unmade(error, "not written", self.lang)
                continue
            # What was typed and is in no draft stays when another draft is made.
            text = self.chosen.get(field["id"], "")
            own = text[len(self.drafted):].strip() if self.drafted and text.startswith(self.drafted) else text
            self.drafted = made["text"]
            self.chosen[field["id"]] = "\n\n".join(part for part in (self.drafted, own) if part)
            return await self._change(field)

    async def _wrong(self, field: dict, value: str) -> str:
        """Why this cannot be so, as the host says it, or nothing. Making it says so too."""
        try:
            found = await asyncio.to_thread(self.host.post, "/api/agent/presets", self._body(self.chosen | {field["id"]: value.strip()}) | {"action": "check"})
            problem = found["wrong"].get(field["id"]) or {}
        except Exception:  # noqa: BLE001 - making it says what is wrong
            return ""
        return self.t(problem.get("error_zh", ""), problem.get("error", ""))

    async def _change(self, field: dict) -> None:
        id, kind, label = field["id"], field["kind"], tr(field["label"], self.lang)
        value = self.chosen.get(id, "")
        if kind == "persona":
            value = await views.ask(label, value, lines=True, placeholder=tr(field.get("example"), self.lang),
                                    hint=self.t("Enter 确定 · Ctrl+J 换行 · Esc 取消", "Enter keep · Ctrl+J new line · Esc cancel"))
        elif kind == "model":
            used = str((await self._entry("") or {}).get("id") or "")
            # The one that is used anyway is not a choice: the agent goes on with it when it is changed.
            if (value := await _pick_model(self.host, label, value or used, self.lang, allow_default=False)) == used:
                value = ""
        elif kind == "avatar":
            value = await self._one(f"{label} · #rrggbb", field["options"], value, typed=True)
        elif kind == "folder":
            value = await self._ask(label, value)
        elif kind in ("text", "id", "money"):
            value = await self._ask(label, value, check=lambda typed: self._wrong(field, typed))
        else:
            raise ValueError(f"no way to ask for {kind}")
        if value is not None:
            self.chosen[id] = value.strip()
            self.at += not self.more  # on to the next

    async def _entry(self, id: str) -> dict | None:
        """The model that it would have, with this one chosen."""
        return await _resolve_model_entry(self.host, None, is_identity=True, own={"agent.model": id})

    def _shown(self, field: dict) -> str:
        value = self.chosen.get(field["id"], "")
        if field["kind"] == "model":
            value = self.model
        elif field["kind"] == "avatar" and value:
            value = _of(field["options"], value, self.lang)
        return _row(tr(field["label"], self.lang), value)

    def _body(self, chosen: dict) -> dict:
        body = {id: value for id, value in chosen.items() if value} | {"lang": self.lang}
        if "avatar" in body:
            body["avatar_preset"] = body.pop("avatar")
        for field in self.offered["fields"]:
            if field["kind"] == "money" and field["id"] in body:
                with contextlib.suppress(ValueError):  # what is no number is refused as it was typed
                    body[field["id"]] = float(body[field["id"]])
        return body

    async def _create(self) -> dict | None:
        if lacking := next((field for field in self.offered["fields"] if field.get("required") and not self.chosen.get(field["id"])), None):
            return await self._change(lacking)
        try:
            made = await asyncio.to_thread(self.host.post, "/api/agent/identity", self._body(self.chosen) | {"action": "new"}, 120.0)
        except Exception as error:  # noqa: BLE001 - said; what was chosen stays
            self.said = unmade(error, "not created", self.lang)
            return None
        if "problem" in made:
            await views.read(tr(self.offered["title"], self.lang), self.word("workspace not opened", name=made["name"]))
        return {"id": made["identity"], "name": made["name"]}

    async def _import(self, kind: str) -> dict | None:
        try:
            made = await asyncio.to_thread(self.host.post, "/api/agent/take", {"action": "import", "kind": kind}, 120.0)
        except Exception as error:  # noqa: BLE001 - said; what was chosen stays
            self.said = unmade(error, "not imported", self.lang)
            return None
        return {"id": made["identity"], "name": made["name"]}

    async def _show_more(self) -> None:
        self.more = True

    def _rows(self) -> list:
        """What there is in the list: how a row is shown, and what it does."""
        rows = []
        for field in self.offered["fields"]:
            if self.more or not field.get("more"):
                rows.append((self._shown(field), lambda field=field: self._change(field)))
                if field["kind"] == "persona":
                    rows.append((self.word("write for me"), lambda field=field: self._write(field)))
        if not self.more:
            rows.append((self.word("more"), self._show_more))
        rows += [(self.word("import", name=PRODUCTS.get(one["kind"], one["kind"])), lambda kind=one["kind"]: self._import(kind)) for one in self.here]
        return [*rows, (self.word("create"), self._create)]

    async def run(self) -> dict | None:
        while True:
            self.model = _model_label(await self._entry(self.chosen.get("model", "")) or {}, self.lang)
            rows = self._rows()
            at = await self._browse(tr(self.offered["title"], self.lang), [shown for shown, _ in rows], self.at, self.t("↑↓ 移动 · Enter 更改 · Esc 取消", "↑↓ move · Enter change · Esc cancel"))
            if at is None:
                if not any(self.chosen.values()) or await views.confirm(self.t("放弃填写的内容？", "Discard what you entered?"), yes=self.t("放弃", "Discard"), no=self.t("继续填写", "Keep editing"),
                                                                        hint=self.t("↑↓ 选择 · Enter 确定 · Esc 取消", "↑↓ move · Enter choose · Esc cancel")):
                    return None
                continue
            self.at = at
            if made := await rows[at][1]():
                return made


async def new_agent(host, lang: str | None = None) -> dict | None:
    """Has the user choose a new agent, and makes it: {id, name}, or None when left."""
    here = []
    with contextlib.suppress(Exception):  # without the app's package nothing is found elsewhere
        here = (await asyncio.to_thread(host.get, "/api/app/elsewhere")).get("found") or []
    return await _Form(host, lang or await language(host), await asyncio.to_thread(host.get, "/api/agent/presets"), here).run()
