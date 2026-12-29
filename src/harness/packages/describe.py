"""One package as every frontend shows it: describe() of an installed row, a registry row,
info() or install()'s found gives its columns, its facts [{key, label, value}] and its lines."""

import re

from ..core.format import clip
from ..texts import t
from ..words import spoken, word

# The columns of a list of installed packages and of a list of the registry's.
COLUMNS = {"installed": ("name", "version", "scope", "on", "source", "provides", "problem"),
           "available": ("name", "version", "installed", "provides", "summary")}


def _source(source) -> str:
    """Where a package came from: `registry:URL` said as the registry at URL."""
    return str(source or "").replace("registry:", t("package value", "registry"), 1)


def _summary(found: dict) -> str:
    """What a package says it is for. Its manifest says it in one language: in Chinese one that has no Chinese there has its name only (as in the app,
    modules_workbench_logic.js, summaryOf)."""
    text = str(found.get("summary") or "")
    return text if spoken() != "zh" or re.search("[\u4e00-\u9fff]", text) else ""


def describe(found: dict, width: int = 0) -> dict:
    """`found` as text; `width` cuts the provides column."""
    versions, installed, listed = found.get("versions") or [], found.get("installed"), "enabled" in found
    version = found.get("version") or (versions[-1]["version"] if versions else "")
    provides = "; ".join(f"{word('brings', kind)}: {', '.join(map(str, names))}"
                         for kind, names in (found.get("provides") or {}).items() if names)
    facts = [{"key": key, "label": word("module fact", key), "value": str(value)} for key, value in [
        ("installed", t("package value", "from", version=installed["version"], scope=installed.get("scope", "user"),  # info()'s
                        source=_source(installed.get("source")), path=installed.get("path", ""))
         if isinstance(installed, dict) else installed),
        ("problem", found.get("problem")), ("provides", provides),
        ("depends", ", ".join(f"{name} {spec}".rstrip() for name, spec in (found.get("depends") or {}).items())),
        ("services", ", ".join(found.get("services") or [])),
        *(("environment", f"{environment['for']}: {', '.join(environment.get('requirements') or []) or '-'}")
          for environment in found.get("environments") or []),
        *(("skill", f"{skill}: {', '.join(wanted)}") for skill, wanted in (found.get("skill_requirements") or {}).items()),
        ("commands", ", ".join(found.get("commands") or [])), ("code", t("package value", "yes") if found.get("code") else ""),
        ("platforms", ", ".join(found.get("platforms") or [])),
        ("versions", ", ".join(row["version"] + ("" if row.get("fits", True) else t("package value", "no fit")) for row in versions)),
        ("registry", versions and found.get("registry")),
        ("problem", found.get("registry_problem") and t("package value", "registry problem", problem=found["registry_problem"]))] if value]
    summary = _summary(found)
    title = f"{found['name']} {version}".rstrip() + (f": {summary}" if summary else "")
    return {"name": found["name"], "version": version, "summary": summary,
            "scope": found.get("scope", "user") if listed else "", "on": t("package value", "on" if found.get("enabled") else "off") if listed else "",
            "source": _source(found.get("source")) + (t("package value", "linked") if found.get("link") else ""),
            "installed": installed.get("version", "") if isinstance(installed, dict) else installed or "",
            "provides": clip(provides, width) if width else provides, "problem": found.get("problem") or "",
            "facts": facts, "lines": [title, *(f"{item['label']}: {item['value']}" for item in facts)]}


def rows(found: list[dict], columns: str = "installed", width: int = 0) -> list[dict]:
    """A list of packages as the rows of a table of COLUMNS[columns]."""
    return [{column: described[column] for column in COLUMNS[columns]} for described in (describe(item, width) for item in found)]
