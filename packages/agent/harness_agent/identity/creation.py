"""How an agent is made: what there is to choose (`FIELDS`), and the one way it is made with that (`create`).

The desktop app, the terminal chat and the command line show these fields, under these names and in this order, and give what was chosen to `create`; so do the first run, and whoever brings an
agent from elsewhere (`take.py`). None of them has a field, a name or a rule of its own."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from harness_agent.identity import presets
from harness_agent.identity.pinyin import READINGS
from harness_agent.memory import state
from harness_agent.memory.state import Identity, IdentityError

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


def id_from(name: str, root: Path | None = None) -> str:
    """The id that an agent of this name gets when none is chosen: the name as it is read in the letters a to z, which no other has."""
    base = re.sub(r"[^a-z0-9_]+", "-", "".join(map(_read, unicodedata.normalize("NFKC", str(name)).lower())))[:48].strip("-_") or "agent"
    found, number = base, 2
    while (state.agents_root(root) / found).exists():
        found, number = f"{base}-{number}", number + 1
    return found


def create(given: Mapping[str, Any], *, root: Path | None = None) -> Identity:
    """A new agent with what was chosen, by the names of `FIELDS`; nothing is there of it if any of that cannot be. Its world begins when its life does (`harness_agent.runtime.life`).

    - `name`, else it is called by its `id`; one of the two is given;
    - `text`: who it is. `persona`, `{choice: value}`: the same as a draft in the language `lang`, before the `text` if both are given;
    - `avatar_preset`; `avatar`, the bytes of a PNG, and `avatar_source`; `accessories`, what it wears at first, each with the fields it is drawn by (`harness_agent.agent.accessories`);
    - `settings`, `{"section.key": value}`, `limit` and `work_directory`."""
    from harness_agent.world.model import checked_limit

    name, id = str(given.get("name") or "").strip(), str(given.get("id") or "").strip()
    if not name and not id:
        raise IdentityError("an agent needs a name")
    try:
        limit = checked_limit(given.get("limit"))
        persona = presets.checked(given.get("persona") or {})
    except ValueError as error:
        raise IdentityError(str(error)) from None
    text = str(given.get("text") or "").strip()
    if persona:
        text = presets.synthesize(persona, name=name or id, lang=given.get("lang"), extra_text=text)
    identity = state.create(id or id_from(name, root), display=name or None, root=root, settings=given.get("settings"), text=text, avatar_preset=given.get("avatar_preset"),
                            avatar_bytes=given.get("avatar"), avatar_source=given.get("avatar_source"), worn=given.get("accessories"), work_directory=given.get("work_directory"), limit=limit)
    if owner := persona.get("owner_name"):
        presets.save_owner_profile(owner, root=root)
    return identity


__all__ = ["FIELDS", "TITLE", "create", "id_from", "offered"]
