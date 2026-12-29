"""A new agent, chosen in the terminal: one list of what there is to choose, as `/api/agent/presets` says it, each with what is chosen. The first run, a chat that has no agent yet and /agent show it, and
it gives what was chosen to the route by which every frontend makes one."""

from __future__ import annotations

import asyncio
import contextlib

from . import views
from .settings import _pick_model, lang_of, t, tr


async def language(host) -> str:
    try:
        return lang_of(((await asyncio.to_thread(host.get, "/api/app/settings")) or {}).get("values"))
    except Exception:  # noqa: BLE001 - the language of the computer
        return lang_of(None)


def _line(value) -> str:
    """What was typed, in one line of a list."""
    words = " ".join(str(value).split())
    return words if len(words) <= 48 else words[:47] + "…"


def _of(options, value, lang: str) -> str:
    return next((tr(one["label"], lang) for one in options if one["id"] == value), str(value))


class _Form:
    def __init__(self, host, lang: str, offered: dict) -> None:
        self.host, self.lang, self.offered = host, lang, offered
        self.chosen, self.persona, self.more = {}, {one["id"]: one["value"] for one in offered["persona"]}, False

    def t(self, zh: str, en: str) -> str:
        return t(zh, en, self.lang)

    def _row(self, label: str, value) -> str:
        # A character of Chinese takes two places in a terminal.
        return f"{label}{' ' * max(26 - sum(2 if ord(one) > 0x2e7f else 1 for one in label), 1)}{value}".rstrip()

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

    async def _persona(self, field: dict) -> None:
        """Who it is: in one's own words, or a draft of them from the choices that there are."""
        at = 0
        label = tr(field["label"], self.lang)
        while True:
            rows = [self._row(tr(one["label"], self.lang), ", ".join(_of(one["options"], each, self.lang) for each in self.persona[one["id"]]) if one["kind"] == "some"
                              else _of(one["options"], self.persona[one["id"]], self.lang) if one["kind"] == "one" else self.persona[one["id"]]) for one in self.offered["persona"]]
            picked = await views.browse(label, [self._row(self.t("文字", "Text"), _line(self.chosen.get("text", ""))), *rows, self.t("起草", "Draft")], current=at,
                                        hint=self.t("↑↓ 移动 · Enter 更改 · Esc 返回", "↑↓ move · Enter change · Esc back"))
            if picked is None:
                return
            at = picked[1]
            if at == 0 or at == len(rows) + 1:
                text = self.chosen.get("text", "")
                if at:
                    text = (await asyncio.to_thread(self.host.post, "/api/agent/presets", {"action": "synthesize", "persona": self.persona, "name": self.chosen.get("name", ""), "lang": self.lang}))["text"]
                typed = await views.ask(label, text, lines=True, hint=self.t("Enter 确定 · Ctrl+J 换行 · Esc 取消", "Enter keep · Ctrl+J new line · Esc cancel"))
                if typed is not None:
                    self.chosen["text"] = typed.strip()
                continue
            one = self.offered["persona"][at - 1]
            if one["kind"] == "some":
                await self._some(one)
            else:
                said = tr(one["label"], self.lang)
                value = await (self._one(said, one["options"], self.persona[one["id"]]) if one["kind"] == "one" else self._ask(said, self.persona[one["id"]]))
                if value is not None:
                    self.persona[one["id"]] = value

    async def _change(self, field: dict) -> None:
        id, kind, label = field["id"], field["kind"], tr(field["label"], self.lang)
        if kind == "persona":
            return await self._persona(field)
        if kind == "model":
            value = await _pick_model(self.host, label, self.chosen.get(id, ""), self.lang)
        elif kind == "avatar":
            value = await self._one(f"{label} · #rrggbb", field["options"], self.chosen.get(id), typed=True)
        elif kind in ("text", "id", "folder", "money"):
            value = await self._ask(label, self.chosen.get(id, ""))
        else:
            raise ValueError(f"no way to ask for {kind}")
        if value is not None:
            self.chosen[id] = value.strip()

    def _shown(self, field: dict) -> str:
        value = self.chosen.get(field["id"], "")
        if field["kind"] == "model" and not value:
            value = self.t("跟随全局默认", "Follow global default")
        elif field["kind"] == "avatar" and value:
            value = _of(field["options"], value, self.lang)
        return self._row(tr(field["label"], self.lang), _line(value))

    def _body(self) -> dict:
        body = {id: value for id, value in self.chosen.items() if value} | {"action": "new", "lang": self.lang}
        if "avatar" in body:
            body["avatar_preset"] = body.pop("avatar")
        for field in self.offered["fields"]:
            if field["kind"] == "money" and field["id"] in body:
                with contextlib.suppress(ValueError):  # what is no number is refused as it was typed
                    body[field["id"]] = float(body[field["id"]])
        return body

    async def run(self) -> dict | None:
        fields, at = self.offered["fields"], 0
        title = tr(self.offered["title"], self.lang)
        while True:
            shown = [field for field in fields if self.more or not field.get("more")]
            rows = [self._shown(field) for field in shown] + ([] if self.more else [self.t("更多", "More")]) + [self.t("创建", "Create")]
            picked = await views.browse(title, rows, current=min(at, len(rows) - 1), hint=self.t("↑↓ 移动 · Enter 更改 · Esc 取消", "↑↓ move · Enter change · Esc cancel"))
            if picked is None:
                return None
            at = picked[1]
            try:
                if at < len(shown):
                    await self._change(shown[at])
                    at += shown[at]["id"] in self.chosen and not self.more  # on to the next
                elif not self.more and at == len(shown):
                    self.more = True
                elif lacking := [index for index, field in enumerate(shown) if field.get("required") and not self.chosen.get(field["id"])]:
                    at = lacking[0]
                    await self._change(shown[at])
                else:
                    made = await asyncio.to_thread(self.host.post, "/api/agent/identity", self._body(), 120.0)
                    if "problem" in made:
                        await views.failed(self.t("工作区未连接", "The workspace was not connected"), made["problem"]["error"])
                    return {"id": made["identity"], "name": made["name"]}
            except Exception as error:  # noqa: BLE001 - said; what was chosen stays
                await views.failed(self.t("操作失败", "That did not work"), error)


async def new_agent(host, lang: str | None = None) -> dict | None:
    """Has the user choose a new agent, and makes it: {id, name}, or None when left."""
    return await _Form(host, lang or await language(host), await asyncio.to_thread(host.get, "/api/agent/presets")).run()
