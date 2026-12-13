"""Global skill sources & promoted skills: set up once on this computer (`$HARNESS_HOME/skills`
and `$HARNESS_HOME/skill-sources.json`), with per-bot access controlled via `Identity.access_policy()`.

A skill is a folder with a SKILL.md (the format Agent Skills, OpenClaw, Hermes and Claude Code
share), so skills written elsewhere can be brought in once globally. A source is named the way
harness install and harness agent adopt name where something comes from:

    a folder or a SKILL.md on this computer       ~/skills/expenses, ./SKILL.md
    a repository                                  github:OWNER/REPO[#FOLDER], git:URL[@REF][#FOLDER],
                                                  https://github.com/OWNER/REPO[/tree/REF/FOLDER]
    an archive or one SKILL.md at an address      https://example.com/skills.zip, https://example.com/SKILL.md

It holds one skill (a SKILL.md at its top) or several (every folder in it with a SKILL.md).
Legacy per-identity `skill-sources.json` entries and `source == "installed"` skills are migrated
idempotently into the global catalog while leaving each bot's own self-learned skills untouched.
Self-learned skills can be promoted to the global catalog via `promote_learned_skill()`.

The host route /api/agent/skill_sources is skill_sources(); harness skills and
harness.sdk.Agent do the same."""

import os
import re
import shutil
import tempfile
import time
from pathlib import Path

from harness.sdk import Problem

from harness_agent.memory.learning import parse_skill_md
from harness_agent.memory.state import agents_root, read, save

FILE = "skill-sources.json"
# How deep in a source a SKILL.md is looked for, and how many skills one source may bring.
DEPTH, MOST = 5, 200
SKIPPED = {".git", "node_modules", "__pycache__", ".venv"}


def _data_dir(life=None, data_dir: Path | None = None) -> Path:
    if data_dir is not None:
        return Path(data_dir)
    if life is not None and getattr(getattr(life, "identity", None), "root", None) is not None:
        root = Path(life.identity.root)
        if root.name == "agents":
            return root.parent
    from harness.sdk import data as harness_data

    return Path(harness_data())


def global_skills_root(data_dir: Path | None = None, *, life=None) -> Path:
    return _data_dir(life=life, data_dir=data_dir) / "skills"


def _sources_file(data_dir: Path | None = None, *, life=None) -> Path:
    return _data_dir(life=life, data_dir=data_dir) / FILE


def _kept(data_dir: Path | None = None, *, life=None) -> list:
    return [dict(row) for row in read(_sources_file(data_dir, life=life), [])]


def _slug(name) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", str(name).lower()).strip("_")[:60] or "skill"


def _spec(text: str) -> str:
    """The source as harness.packages.sources parses it (github:OWNER/REPO[#FOLDER] is its git form)."""
    github = re.match(r"^github:([A-Za-z0-9-]+)/([A-Za-z0-9._-]+?)(?:\.git)?(?:#(.*))?$", text)
    if github:
        return f"git:github.com/{github.group(1)}/{github.group(2)}" + (f"#{github.group(3)}" if github.group(3) else "")
    return text


def _fetched(text: str, into: Path, log) -> tuple:
    """(the folder holding what the source `text` has, its kind: path, git or url)."""
    from harness.sdk import package_sources as sources

    text = str(text or "").strip()
    if not text:
        raise Problem("name where the skills come from", "a folder, a SKILL.md, github:OWNER/REPO, or an address",
                      code="no_source")
    local = Path(os.path.expanduser(text))
    try:
        if local.is_file() and local.suffix.lower() == ".md":
            folder = into / "one"
            folder.mkdir(parents=True)
            shutil.copyfile(local, folder / "SKILL.md")
            return folder, "path"
        if re.match(r"^https?://", text) and text.split("?")[0].lower().endswith(".md"):
            from harness.sdk import open_url

            log(f"downloading {text}")
            with open_url(text, timeout=60) as response:
                data = response.read(1_000_001)
            if len(data) > 1_000_000:
                raise ValueError("larger than 1 MB")
            folder = into / "one"
            folder.mkdir(parents=True)
            (folder / "SKILL.md").write_bytes(data)
            return folder, "url"
        parsed = sources.parse(_spec(text))
        if parsed.kind == "registry":
            raise ValueError("this names a package of the registry, not a place skills are kept")
        folder, _ = sources.fetch(parsed, into, log=log)
        return Path(folder), parsed.kind
    except Problem:
        raise
    except (ValueError, OSError) as error:
        raise Problem(f"{text} could not be read: {' '.join(str(error).split())[:300]}",
                      "give a folder or a SKILL.md here, github:OWNER/REPO[#FOLDER], or the address of an archive "
                      "or of a SKILL.md", code="source_unreadable") from None


def _skills_in(folder: Path) -> list:
    """The skills a source holds: [(folder, {name, description, body})], itself when it has a
    SKILL.md at its top, else every folder in it that has one."""
    found = []
    tops = [folder] if (folder / "SKILL.md").is_file() else []
    if not tops:
        for root, folders, files in os.walk(folder):
            folders[:] = sorted(name for name in folders if name not in SKIPPED)
            if len(Path(root).relative_to(folder).parts) >= DEPTH:
                folders[:] = []
            if "SKILL.md" in files:
                tops.append(Path(root))
                folders[:] = []  # a skill's own folders are its files
    for top in tops[:MOST]:
        try:
            found.append((top, parse_skill_md((top / "SKILL.md").read_text(encoding="utf-8", errors="replace"))))
        except ValueError:
            continue
    return found


def migrate_legacy_identity_sources(data_dir: Path | None = None, *, root: Path | None = None) -> dict:
    """Idempotently migrate legacy per-identity `skill-sources.json` and `source == 'installed'`
    skills into `<data_dir>/skill-sources.json` and `<data_dir>/skills/`. Self-learned skills
    (`source != 'installed'`) remain untouched inside their identity."""
    base_dir = _data_dir(data_dir=data_dir)
    ag_root = Path(root) if root is not None else (base_dir / "agents" if data_dir is not None else agents_root())
    if not ag_root.is_dir():
        return {"migrated_sources": 0, "migrated_skills": 0}
    g_root = global_skills_root(base_dir)
    g_sources_file = _sources_file(base_dir)
    existing_sources = _kept(base_dir)
    seen_from = {row.get("from"): row for row in existing_sources if isinstance(row, dict) and row.get("from")}
    taken_ids = {row.get("id") for row in existing_sources if isinstance(row, dict) and row.get("id")}
    sources_dirty = False
    migrated_sources = 0
    migrated_skills = 0

    for id_dir in sorted(ag_root.iterdir(), key=lambda p: p.name.lower()):
        if not id_dir.is_dir() or id_dir.name.startswith("."):
            continue
        legacy_file = id_dir / FILE
        legacy_skills_dir = id_dir / "skills"
        if legacy_file.is_file():
            legacy_rows = read(legacy_file, [], recover=True)
            if isinstance(legacy_rows, list):
                for row in legacy_rows:
                    if not isinstance(row, dict) or not row.get("from"):
                        continue
                    src_from = row["from"]
                    if src_from in seen_from:
                        target_row = seen_from[src_from]
                        merged = sorted({*(target_row.get("skills") or ()), *(row.get("skills") or ())})
                        if merged != target_row.get("skills"):
                            target_row["skills"] = merged
                            sources_dirty = True
                        continue
                    rid = str(row.get("id") or _slug(Path(src_from.split("#")[-1].rstrip("/")).stem or "source")[:24])
                    if rid in taken_ids:
                        base = rid[:20]
                        rid = next(f"{base}_{n}" for n in range(2, 1000) if f"{base}_{n}" not in taken_ids)
                    taken_ids.add(rid)
                    new_row = {**row, "id": rid}
                    existing_sources.append(new_row)
                    seen_from[src_from] = new_row
                    sources_dirty = True
                    migrated_sources += 1
            try:
                legacy_file.unlink()
            except OSError:
                pass

        if legacy_skills_dir.is_dir():
            for sdir in sorted(legacy_skills_dir.iterdir(), key=lambda p: p.name.lower()):
                if not sdir.is_dir() or sdir.is_symlink() or sdir.name.startswith("."):
                    continue
                origin = read(sdir / "origin.json", {}, recover=True)
                if not isinstance(origin, dict) or origin.get("source") != "installed":
                    continue
                dest = g_root / sdir.name
                g_root.mkdir(parents=True, exist_ok=True)
                if not dest.exists():
                    shutil.copytree(sdir, dest, ignore=shutil.ignore_patterns(*SKIPPED))
                    migrated_skills += 1
                try:
                    shutil.rmtree(sdir)
                except OSError:
                    pass

    if sources_dirty:
        g_sources_file.parent.mkdir(parents=True, exist_ok=True)
        save(g_sources_file, existing_sources)
    return {"migrated_sources": migrated_sources, "migrated_skills": migrated_skills}


def authorized_global_skill_dirs(identity, *, data_dir: Path | None = None) -> dict[str, Path]:
    """Return `{name: folder}` of globally enabled skills in `<data_dir>/skills` that
    `identity.access_policy()` allows and that are not shadowed by the identity's own skills."""
    from harness.sdk import Settings, access as access_mod

    base_dir = _data_dir(data_dir=data_dir)
    if data_dir is None and getattr(identity, "root", None) is not None and Path(identity.root).name == "agents":
        base_dir = Path(identity.root).parent
    g_root = global_skills_root(base_dir)
    if not g_root.is_dir():
        return {}
    try:
        off = set((Settings(base_dir).get().get("skills") or {}).get("off") or ())
    except Exception:
        off = set()
    policy = identity.access_policy() if hasattr(identity, "access_policy") else None
    own_root = Path(identity.directory) / "skills"
    allowed: dict[str, Path] = {}
    for folder in sorted(g_root.iterdir(), key=lambda p: p.name.lower()):
        if folder.name.startswith(".") or not folder.is_dir() or folder.is_symlink():
            continue
        doc = folder / "SKILL.md"
        if not doc.is_file() or doc.is_symlink():
            continue
        name = folder.name
        if name in off:
            continue
        if (own_root / name / "SKILL.md").is_file():
            continue
        if policy is not None and not access_mod.allows_item(policy, "skills", name):
            continue
        allowed[name] = folder
    return allowed


def promote_learned_skill(identity, name: str, *, data_dir: Path | None = None) -> dict:
    """Copy a bot-learned skill (`<identity>/skills/<name>`) into the global skills catalog
    (`<data_dir>/skills/<name>`) so any authorized Ghost Bot can use it."""
    clean = str(name or "").strip()
    if not clean or "/" in clean or "\\" in clean or clean in (".", ".."):
        raise Problem(f"invalid skill name {name!r}", "choose an existing learned skill", code="no_skill")
    src = (Path(identity.directory) / "skills" / clean).resolve()
    own_root = (Path(identity.directory) / "skills").resolve()
    if own_root not in src.parents or not (src / "SKILL.md").is_file():
        raise Problem(f"no learned skill {clean!r} on {identity.id}", "choose an existing learned skill", code="no_skill")
    base_dir = _data_dir(data_dir=data_dir)
    if data_dir is None and getattr(identity, "root", None) is not None and Path(identity.root).name == "agents":
        base_dir = Path(identity.root).parent
    slug = _slug(clean)
    dest = global_skills_root(base_dir) / slug
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(*SKIPPED, "origin.json"))
    save(dest / "origin.json", {
        "source": "promoted",
        "from_identity": identity.id,
        "from_name": identity.name,
        "time": time.time(),
    })
    return {"name": slug, "path": str(dest), "from_identity": identity.id}


def delete_global_skill(name: str, *, data_dir: Path | None = None, life=None) -> dict:
    """Delete a user-installed or promoted global skill from `<data_dir>/skills/<name>`."""
    clean = str(name or "").strip()
    if not clean or "/" in clean or "\\" in clean or clean in (".", ".."):
        raise Problem(f"invalid skill name {name!r}", "choose an existing global skill", code="no_skill")
    g_root = global_skills_root(data_dir, life=life).resolve()
    target = (g_root / clean).resolve()
    if g_root not in target.parents or not target.is_dir():
        raise Problem(f"no global skill {clean!r}", "only user-installed or promoted global skills can be removed here",
                      code="no_skill")
    shutil.rmtree(target)
    return {"deleted": clean}


def _existing_global_skill_names(data_dir: Path) -> set[str]:
    root = global_skills_root(data_dir)
    if not root.is_dir():
        return set()
    return {
        folder.name
        for folder in root.iterdir()
        if folder.is_dir() and not folder.name.startswith(".") and (folder / "SKILL.md").is_file()
    }


def test(life, source, log=None, *, data_dir: Path | None = None) -> dict:
    """Read a source without taking anything in: {from, kind, skills: [{name, description,
    program}], seconds}. `source`: where it is, or the id of one that was added."""
    log = log or (lambda message: None)
    base_dir = _data_dir(life=life, data_dir=data_dir)
    text = next((row["from"] for row in _kept(base_dir) if row["id"] == source), str(source or ""))
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="harness-skills-") as temporary:
        folder, kind = _fetched(text, Path(temporary), log)
        skills = [{"name": parsed["name"], "description": parsed["description"],
                   "program": (top / "program.py").is_file()} for top, parsed in _skills_in(folder)]
    if not skills:
        raise Problem(f"{text} holds no skill", "a skill is a folder with a SKILL.md that names it (name: in its "
                      "front matter)", code="no_skills")
    return {"from": text, "kind": kind, "skills": skills, "seconds": round(time.monotonic() - started, 1)}


def _take(base_dir: Path, top: Path, parsed: dict, source: dict, *, clock=time.time) -> str:
    """One skill of a source into the global skills folder: its folder, its program set aside, its origin."""
    name = _slug(parsed["name"])
    target = global_skills_root(base_dir) / name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(top, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns(*SKIPPED))
    waits = (target / "program.py").is_file()
    if waits:
        os.replace(target / "program.py", target / "program.proposed.py")
    save(target / "origin.json", {"source": "installed", "from": source["from"], "skill_source": source["id"],
                                  "time": clock(), "evidence": "proposed",
                                  **({"waits": "its own test here"} if waits else {})})
    return name


def _read_in(base_dir: Path, row: dict, log, *, clock=time.time) -> tuple:
    """Read the source of `row` and take in the global skills not yet present."""
    have = _existing_global_skill_names(base_dir)
    taken, left = [], []
    with tempfile.TemporaryDirectory(prefix="harness-skills-") as temporary:
        folder, kind = _fetched(row["from"], Path(temporary), log)
        row["kind"] = kind
        found = _skills_in(folder)
        if not found:
            raise Problem(f"{row['from']} holds no skill", "a skill is a folder with a SKILL.md that names it "
                          "(name: in its front matter)", code="no_skills")
        for top, parsed in found:
            name = _slug(parsed["name"])
            if name in have:
                left.append(name)
                continue
            taken.append(_take(base_dir, top, parsed, row, clock=clock))
            have.add(name)
    row["checked"] = clock()
    row["skills"] = sorted({*row.get("skills", []), *taken})
    return taken, [name for name in left if name not in row["skills"]]


def add(life, source, log=None, *, data_dir: Path | None = None) -> dict:
    """Add a global skill source and take its skills into `<data_dir>/skills/`."""
    log = log or (lambda message: None)
    base_dir = _data_dir(life=life, data_dir=data_dir)
    migrate_legacy_identity_sources(base_dir)
    clock = getattr(life, "clock", time.time) if life is not None else time.time
    text = str(source or "").strip()
    rows = _kept(base_dir)
    if any(row["from"] == text for row in rows):
        raise Problem(f"{text} is a skill source already", "the-harness skills update reads it again", code="source_exists")
    taken = {row["id"] for row in rows}
    base = _slug(Path(text.split("#")[-1].rstrip("/")).stem or "source")[:24]
    identifier = base if base not in taken else next(f"{base}_{n}" for n in range(2, 1000) if f"{base}_{n}" not in taken)
    row = {"id": identifier, "from": text, "added": clock(), "skills": []}
    added, skipped = _read_in(base_dir, row, log, clock=clock)
    save(_sources_file(base_dir), [*rows, row])
    return {"id": identifier, "from": text, "kind": row["kind"], "added": added, "skipped": skipped}


def update(life, identifier=None, log=None, *, data_dir: Path | None = None) -> dict:
    """Read global skill sources again (or the one named) and take in new skills."""
    log = log or (lambda message: None)
    base_dir = _data_dir(life=life, data_dir=data_dir)
    migrate_legacy_identity_sources(base_dir)
    clock = getattr(life, "clock", time.time) if life is not None else time.time
    rows = _kept(base_dir)
    if identifier and not any(row["id"] == identifier for row in rows):
        raise Problem(f"no skill source {identifier!r}", "the-harness skills sources lists them", code="no_source")
    updated = {}
    for row in rows:
        if identifier in (None, row["id"]):
            updated[row["id"]] = _read_in(base_dir, row, log, clock=clock)[0]
    save(_sources_file(base_dir), rows)
    return {"updated": updated}


def remove(life, identifier, keep=False, *, data_dir: Path | None = None) -> dict:
    """Forget a global skill source. The skills it brought are removed with it unless `keep`."""
    base_dir = _data_dir(life=life, data_dir=data_dir)
    migrate_legacy_identity_sources(base_dir)
    rows = _kept(base_dir)
    row = next((row for row in rows if row["id"] == identifier), None)
    if row is None:
        raise Problem(f"no skill source {identifier!r}", "the-harness skills sources lists them", code="no_source")
    removed = []
    g_root = global_skills_root(base_dir)
    if not keep:
        for name in row.get("skills", []):
            folder = g_root / name
            origin = read(folder / "origin.json", {}, recover=True)
            if folder.is_dir() and origin.get("skill_source") == identifier:
                shutil.rmtree(folder)
                removed.append(name)
    save(_sources_file(base_dir), [other for other in rows if other["id"] != identifier])
    return {"removed": identifier, "skills_removed": removed, "skills_kept": [] if not keep else row.get("skills", [])}


def listing(life=None, *, data_dir: Path | None = None) -> dict:
    """{sources: [{id, from, kind, added, checked, skills: [{name, evidence, there}]}],
    shared: [{name, package, entries, read_only}]}: global skill sources and shared libraries."""
    from harness.sdk import learning_libraries as libraries

    base_dir = _data_dir(life=life, data_dir=data_dir)
    migrate_legacy_identity_sources(base_dir)
    g_root = global_skills_root(base_dir)
    have = _existing_global_skill_names(base_dir)
    rows = []
    for row in _kept(base_dir):
        skills_list = []
        for name in row.get("skills", []):
            origin = read(g_root / name / "origin.json", {}, recover=True) if name in have else {}
            skills_list.append({
                "name": name,
                "evidence": origin.get("evidence") or ("owner" if name in have else None),
                "there": name in have,
            })
        rows.append({
            "id": row["id"], "from": row["from"], "kind": row.get("kind"),
            "added": row.get("added"), "checked": row.get("checked"),
            "skills": skills_list,
        })
    try:
        shared = [{"name": row.get("name"), "package": row.get("package") or "", "entries": row.get("entries"),
                   "folder": row.get("directory"), "read_only": True} for row in libraries()]
    except (OSError, ValueError):
        shared = []
    return {"sources": rows, "shared": shared}


def skill_sources(server, body):
    """GET: global skill sources and shared libraries. POST {action: add | remove |
    test | update | delete_global_skill, from | id | name, keep}: the sources after it, and `result`."""
    from harness_agent.host import _one

    app_dir = getattr(getattr(server, "app", None), "directory", None)
    data_dir = Path(app_dir) if app_dir else None
    action = _one(body.get("action"))
    result = None
    if action == "add":
        result = add(None, body.get("from"), data_dir=data_dir)
    elif action == "remove":
        result = remove(None, body.get("id"), keep=bool(body.get("keep")), data_dir=data_dir)
    elif action == "test":
        result = test(None, body.get("id") or body.get("from"), data_dir=data_dir)
    elif action == "update":
        result = update(None, body.get("id"), data_dir=data_dir)
    elif action == "delete_global_skill":
        result = delete_global_skill(body.get("name"), data_dir=data_dir)
    elif action:
        raise Problem(f"no action {action!r} for skill sources",
                      "the actions are add, remove, test, update and delete_global_skill",
                      code="no_action")
    return {**listing(data_dir=data_dir), **({"result": result} if result is not None else {})}
