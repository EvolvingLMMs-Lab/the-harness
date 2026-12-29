"""How an agent is made: what there is to choose (`FIELDS`), and the one way it is made with that (`create`).

The desktop app, the terminal chat and the command line show these fields, under these names and in this order, and give what was chosen to `create`; so do the first run, and whoever brings an
agent from elsewhere (`take.py`). None of them has a field, a name or a rule of its own: what cannot be chosen, and the sentence that says so, is `wrong`, which a frontend asks while it is typed."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from harness.sdk import Problem
from harness_agent.identity import presets
from harness_agent.identity.pinyin import READINGS
from harness_agent.memory import state
from harness_agent.memory.state import Identity

TITLE = {"zh": "新建伙伴", "en": "New partner"}

# `kind` is how a frontend asks for it. A field that is `more` is not asked for at first: a frontend has it where one finds what else there is. `example`: what an
# empty field can show of what is to be there.
FIELDS: tuple[dict[str, Any], ...] = (
    {"id": "name", "kind": "text", "label": {"zh": "名字", "en": "Name"}, "required": True},
    {"id": "avatar", "kind": "avatar", "label": {"zh": "形象", "en": "Look"}, "options": list(presets.AVATAR_PRESETS)},
    {"id": "model", "kind": "model", "label": {"zh": "模型", "en": "Model"}},
    {"id": "text", "kind": "persona", "label": {"zh": "人设", "en": "Persona"},
     "example": {"zh": "说话简短，先说结论。熟悉前端，喜欢猫。", "en": "Brief, answers first. Knows front-end work and likes cats."}},
    {"id": "workspace", "kind": "folder", "label": {"zh": "工作区", "en": "Workspace"}},
    {"id": "id", "kind": "id", "label": {"zh": "ID", "en": "ID"}, "more": True},
    {"id": "limit", "kind": "money", "label": {"zh": "24 小时上限（US$）", "en": "24-hour limit (US$)"}, "more": True},
    {"id": "work_directory", "kind": "folder", "label": {"zh": "个人空间", "en": "Own folder"}, "more": True},
)


def offered(root: Path | None = None) -> dict[str, Any]:
    """What a frontend shows to have an agent made: `title`, `fields` and `persona`, the choices that a persona is drafted from, each with its `value` at first."""
    owner = presets.read_owner_profile(root).get("owner_name")
    return {"title": TITLE, "fields": list(FIELDS), "persona": [one | ({"value": owner} if one["id"] == "owner_name" and owner else {}) for one in presets.PERSONA]}


def _read(character: str) -> str:
    """A character in the letters a to z: itself, a letter without its accents, Chinese by its reading (each a word of its own), and any other by what Unicode calls it."""
    if character.isascii():
        return character
    if reading := READINGS.get(character):
        return f"-{reading}-"
    if plain := unicodedata.normalize("NFKD", character).encode("ascii", "ignore").decode():
        return plain
    called = unicodedata.name(character, "").lower()
    if " letter " in called:
        return called.rpartition(" letter ")[2].partition(" with ")[0].rpartition(" ")[2]
    return f"-{called.rpartition(' syllable ')[2]}-" if character.isalpha() or unicodedata.category(character) == "So" else "-"


def _ids(root: Path | None) -> set[str]:
    """The ids that are taken: there is one folder for each, whose name some systems do not tell from the same in capitals."""
    base = state.agents_root(root)
    return {one.name.casefold() for one in base.iterdir()} if base.is_dir() else set()


def _names(root: Path | None, besides: str | None = None) -> set[str]:
    return {state.display_name(state.agents_root(root) / id).casefold() for id in state.identities(root) if id != besides}


def _free(wanted: str, taken: set[str], mark: str) -> str:
    """`wanted`, or the first of it with a number that is not `taken`."""
    found, number = wanted, 2
    while found.casefold() in taken:
        found, number = f"{wanted}{mark}{number}", number + 1
    return found


def id_from(name: str, root: Path | None = None) -> str:
    """The id that an agent of this name gets when none is chosen: the name as it is read in the letters a to z, which no other has."""
    return _free(re.sub(r"[^a-z0-9_]+", "-", "".join(map(_read, unicodedata.normalize("NFKC", str(name)).lower())))[:48].strip("-_") or "agent", _ids(root), "-")


def name_from(name: str, root: Path | None = None) -> str:
    """The name that an agent gets which brings its own from elsewhere, where nobody typed it: that name, which no other has."""
    return _free(str(name).strip(), _names(root), " ")


def wrong_name(name: Any, *, root: Path | None = None, besides: str | None = None) -> Problem | None:
    """Why an agent cannot be called this, as a sentence for the person who types it. One that is renamed is `besides`, by its id: its own name is not another's."""
    name = str(name or "").strip()
    if not name:
        return Problem("Enter a name", code="name_empty", zh="填一个名字")
    if len(name) > 200 or "\n" in name:
        return Problem("A name is one line of at most 200 characters", code="name_long", zh="名字只能有一行，最多 200 个字")
    if name.casefold() in _names(root, besides):
        return Problem(f"Another agent is called {name}. Enter another name", code="name_taken", zh=f"已经有一个伙伴叫“{name}”，换一个名字")
    return None


def wrong(given: Mapping[str, Any], *, root: Path | None = None) -> dict[str, Problem]:
    """What of `given`, as `create` takes it, cannot be as it was typed: a sentence for the person who types it, by the field, in the order of `FIELDS`."""
    from harness_agent.world.model import LIMITS, checked_limit

    name, id, found = str(given.get("name") or "").strip(), str(given.get("id") or "").strip(), {}
    if id and not state.is_identifier(id):
        found["id"] = Problem("An ID has up to 64 letters, digits, - and _, and starts with a letter or a digit", code="id_wrong", zh="ID 最多 64 个字母、数字、- 和 _，以字母或数字开头")
    elif id.casefold() in _ids(root):
        found["id"] = Problem(f"The ID {id} is taken. Enter another", code="id_taken", zh=f"ID {id} 已经有了，换一个")
    called = name or ("" if "id" in found else id)
    if called and (problem := wrong_name(called, root=root)):
        found["name"] = problem
    try:
        checked_limit(given.get("limit"))
    except ValueError:
        found["limit"] = Problem(f"Enter {LIMITS[0]:g}–{LIMITS[1]:g}, or leave it empty for no limit", code="limit_wrong", zh=f"请输入 {LIMITS[0]:g}–{LIMITS[1]:g}，留空为不限")
    return {field["id"]: found[field["id"]] for field in FIELDS if field["id"] in found}


def create(given: Mapping[str, Any], *, root: Path | None = None) -> Identity:
    """A new agent with what was chosen, by the names of `FIELDS`; nothing is there of it if any of that cannot be (`wrong`, or a `ValueError`). Its world begins when its life does (`harness_agent.runtime.life`).

    - `name`, else it is called by its `id`; one of the two is given;
    - `text`: who it is. `persona`, `{choice: value}`: the same as a draft in the language `lang`, before the `text` if both are given;
    - `avatar_preset`; `avatar`, the bytes of a PNG, and `avatar_source`; `accessories`, what it wears at first, each with the fields it is drawn by (`harness_agent.agent.accessories`);
    - `settings`, `{"section.key": value}`, `limit` and `work_directory`."""
    from harness_agent.world.model import checked_limit

    name, id = str(given.get("name") or "").strip(), str(given.get("id") or "").strip()
    if not name and not id:
        raise wrong_name("")
    for problem in wrong(given, root=root).values():
        raise problem
    persona = presets.checked(given.get("persona") or {})
    text = str(given.get("text") or "").strip()
    if persona:
        text = presets.synthesize(persona, name=name or id, lang=given.get("lang"), extra_text=text)
    identity = state.create(id or id_from(name, root), display=name or None, root=root, settings=given.get("settings"), text=text, avatar_preset=given.get("avatar_preset"),
                            avatar_bytes=given.get("avatar"), avatar_source=given.get("avatar_source"), worn=given.get("accessories"), work_directory=given.get("work_directory"), limit=checked_limit(given.get("limit")))
    if owner := persona.get("owner_name"):
        presets.save_owner_profile(owner, root=root)
    return identity


__all__ = ["FIELDS", "TITLE", "create", "id_from", "name_from", "offered", "wrong", "wrong_name"]
