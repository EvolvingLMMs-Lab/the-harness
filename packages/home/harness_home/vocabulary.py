"""ASP v0 vocabulary and capability definitions for Agent Home Space.

Keeps a clean single-inheritance taxonomy rooted at `home.thing` so generic Structure Views
and future cross-space Door handovers (`offer`/`take`) can always fall back cleanly to the
nearest known parent type.
"""

from __future__ import annotations

from typing import Any

NOTE_STATUSES = ("open", "done", "archived")
ACTOR_STATES = ("awake", "working", "dreaming", "sleeping")
MAX_DRAFT_BYTES = 512 * 1024

VOCABULARY: dict[str, Any] = {
    "namespaces": {
        "home": {
            "version": "0.1.0",
            "line": "An agent identity's persistent Home Space: rooms, board, draft workbench, shelf, and presence.",
        }
    },
    "types": {
        "home.thing": {
            "line": "Base entity in a Home Space: title, summary, tags, updated_at, and extensible metadata.",
        },
        "home.room": {
            "parent": "home.thing",
            "line": "A room or zone inside the space (root container for areas, actors, and future habitats).",
        },
        "home.container": {
            "parent": "home.thing",
            "line": "A named area inside a room, such as Board, Workbench, or Shelf.",
        },
        "home.note": {
            "parent": "home.thing",
            "line": "A board note: open idea, question, brief, or reminder (title, body, status, tags).",
        },
        "home.draft": {
            "parent": "home.thing",
            "line": "A sandboxed file-backed draft or experiment inside the Home Space workspace.",
        },
        "home.artifact": {
            "parent": "home.thing",
            "line": "A finished report, plan, or curated output placed on the Shelf.",
        },
        "home.actor": {
            "parent": "home.thing",
            "line": "A participant presence representation (owner or agent): role, state, where, note.",
        },
        "home.door": {
            "parent": "home.thing",
            "line": "A door linking this Home Space to another ASP space.",
        },
    },
    "relations": {
        "home.in": {"line": "A thing is placed inside a container or room."},
        "home.by": {"line": "A thing was created or last updated by an actor."},
        "home.links": {"line": "A thing references another thing."},
    },
    "verbs": {
        "home.pin": {
            "line": "Create or update a note on the Board (or a target container/room).",
            "object": "home.thing",
            "params": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "minLength": 1, "maxLength": 120},
                    "title": {"type": "string", "minLength": 1, "maxLength": 200},
                    "body": {"type": "string", "maxLength": 20000},
                    "tags": {"type": "array", "items": {"type": "string", "maxLength": 40}, "maxItems": 16},
                    "status": {"enum": list(NOTE_STATUSES)},
                    "container": {"type": "string", "minLength": 1, "maxLength": 120},
                },
                "required": ["title"],
                "additionalProperties": False,
            },
            "effect": "change",
            "default": {"end": "done"},
            "stale": "allow",
            "outcomes": ["done", "refused"],
            "reasons": ["home.no_such_thing", "home.invalid_container", "malformed"],
        },
        "home.archive": {
            "line": "Archive (or delete when remove=true) a note or artifact.",
            "object": "home.thing",
            "params": {
                "type": "object",
                "properties": {
                    "remove": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            "effect": "change",
            "default": {"end": "refused", "reason": {"code": "home.no_such_thing"}},
            "stale": "allow",
            "outcomes": ["done", "refused"],
            "reasons": ["home.no_such_thing", "home.protected", "malformed"],
        },
        "home.write_draft": {
            "line": "Write a UTF-8 draft file inside the sandboxed Home workspace and register its home.draft.",
            "params": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "minLength": 1, "maxLength": 240},
                    "content": {"type": "string", "maxLength": MAX_DRAFT_BYTES},
                    "title": {"type": "string", "maxLength": 200},
                    "summary": {"type": "string", "maxLength": 500},
                    "tags": {"type": "array", "items": {"type": "string", "maxLength": 40}, "maxItems": 16},
                },
                "required": ["path", "content"],
                "additionalProperties": False,
            },
            "effect": "change",
            "default": {"end": "done"},
            "stale": "allow",
            "outcomes": ["done", "refused"],
            "reasons": ["home.sandbox_path", "constraint", "malformed"],
        },
        "home.read_draft": {
            "line": "Read the UTF-8 contents of a sandboxed draft file.",
            "object": "home.draft",
            "params": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "minLength": 1, "maxLength": 240},
                },
                "additionalProperties": False,
            },
            "effect": "read",
            "default": {"end": "refused", "reason": {"code": "home.no_such_thing"}},
            "stale": "allow",
            "outcomes": ["done", "refused"],
            "reasons": ["home.no_such_thing", "home.sandbox_path"],
        },
        "home.delete_draft": {
            "line": "Remove a sandboxed draft file and its home.draft entity.",
            "object": "home.draft",
            "params": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "minLength": 1, "maxLength": 240},
                },
                "additionalProperties": False,
            },
            "effect": "change",
            "default": {"end": "refused", "reason": {"code": "home.no_such_thing"}},
            "stale": "allow",
            "outcomes": ["done", "refused"],
            "reasons": ["home.no_such_thing", "home.sandbox_path"],
        },
        "home.publish_artifact": {
            "line": "Publish an artifact onto the Shelf, either from inline text or by promoting a draft.",
            "object": "home.thing",
            "params": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "minLength": 1, "maxLength": 120},
                    "title": {"type": "string", "minLength": 1, "maxLength": 200},
                    "summary": {"type": "string", "maxLength": 1000},
                    "body": {"type": "string", "maxLength": MAX_DRAFT_BYTES},
                    "draft": {"type": "string", "minLength": 1, "maxLength": 240},
                    "source_chat": {"type": "string", "maxLength": 120},
                    "tags": {"type": "array", "items": {"type": "string", "maxLength": 40}, "maxItems": 16},
                    "container": {"type": "string", "minLength": 1, "maxLength": 120},
                },
                "required": ["title"],
                "additionalProperties": False,
            },
            "effect": "change",
            "default": {"end": "done"},
            "stale": "allow",
            "outcomes": ["done", "refused"],
            "reasons": ["home.no_such_thing", "home.invalid_container", "home.sandbox_path", "malformed"],
        },
        "home.move": {
            "line": "Move a thing into another container or room; refuses stale basis.",
            "object": "home.thing",
            "params": {
                "type": "object",
                "properties": {
                    "to": {"type": "string", "minLength": 1, "maxLength": 120},
                },
                "required": ["to"],
                "additionalProperties": False,
            },
            "effect": "change",
            "default": {"end": "refused", "reason": {"code": "home.no_such_thing"}},
            "stale": "refuse",
            "outcomes": ["done", "refused"],
            "reasons": ["stale", "home.no_such_thing", "home.invalid_container", "home.protected"],
        },
        "home.set_status": {
            "line": "Update an actor's presence state (awake, working, dreaming, sleeping) and location.",
            "object": "home.actor",
            "params": {
                "type": "object",
                "properties": {
                    "state": {"enum": list(ACTOR_STATES)},
                    "where": {"type": "string", "maxLength": 160},
                    "note": {"type": "string", "maxLength": 300},
                },
                "required": ["state"],
                "additionalProperties": False,
            },
            "effect": "change",
            "default": {"end": "done"},
            "stale": "allow",
            "outcomes": ["done", "refused"],
            "reasons": ["home.no_such_thing", "malformed"],
        },
    },
    "events": {
        "home.pinned": {"line": "A note was pinned or updated on the Board.", "perceived": "all"},
        "home.archived": {"line": "A note or artifact was archived or removed.", "perceived": "all"},
        "home.draft_written": {"line": "A draft file was created or updated on the Workbench.", "perceived": "all"},
        "home.draft_deleted": {"line": "A draft file was removed from the Workbench.", "perceived": "all"},
        "home.artifact_published": {"line": "An artifact was published onto the Shelf.", "perceived": "all"},
        "home.moved": {"line": "A thing was moved to another container or room.", "perceived": "all"},
        "home.status_changed": {"line": "An actor's presence state changed.", "perceived": "all"},
        "home.edited": {"line": "The space was edited directly.", "perceived": "all"},
        "home.arrived": {"line": "A thing arrived through a door.", "perceived": "all"},
    },
    "constraints": {
        "home.unique_id": {"line": "Every thing in the Home Space has a unique ID."},
        "home.sandbox_path": {"line": "Draft file paths stay strictly inside workspace/."},
        "home.valid_container": {"line": "Placement targets must be an existing room or container."},
        "home.protected": {"line": "Core room, default containers, and actor roots cannot be removed."},
    },
    "forms": {
        "text": {"media": "text/plain", "line": "Compact summary of presence, board notes, drafts, and shelf artifacts."},
    },
    "pages": {
        "home": (
            "# Home Space\n\n"
            "Your persistent local space with a room (`room:studio`), Board (`container:board`), "
            "Workbench (`container:desk`), and Shelf (`container:shelf`).\n\n"
            "- `home.pin`: pin or update a note on the Board (`title`, `body`, `tags`, `status`).\n"
            "- `home.archive`: archive or remove a note/artifact.\n"
            "- `home.write_draft` / `home.read_draft` / `home.delete_draft`: manage sandboxed draft files in `workspace/`.\n"
            "- `home.publish_artifact`: publish an artifact (or promote a draft) onto the Shelf.\n"
            "- `home.move`: move a thing between containers/rooms (checks `basis`).\n"
            "- `home.set_status`: update `actor:agent` or `actor:owner` presence state.\n"
        ),
    },
}

AGENT_VERBS = [
    "home.pin",
    "home.archive",
    "home.write_draft",
    "home.read_draft",
    "home.delete_draft",
    "home.publish_artifact",
    "home.move",
    "home.set_status",
]


def build_capabilities(*, doors: list[dict[str, Any]] | None = None, grace_seconds: float = 30.0) -> dict[str, Any]:
    return {
        "state": "held",
        "lifetime": "lasting",
        "participants": {
            "max": 8,
            "outside": False,
            "grace_seconds": grace_seconds,
            "default_role": "agent",
            "roles": {
                "owner": {
                    "line": "The identity's owner: full access, editing, and consent.",
                    "verbs": ["*"],
                    "edit": True,
                    "consent": True,
                },
                "agent": {
                    "line": "The resident agent: full access to its Home Space.",
                    "verbs": list(AGENT_VERBS),
                    "edit": True,
                },
                "guest": {
                    "line": "Read-only observer.",
                    "verbs": ["home.read_draft"],
                },
            },
        },
        "forms": ["text"],
        "inputs": ["text/plain", "application/json"],
        "edit": {
            "roles": ["owner", "agent"],
            "changes": ["add", "set", "remove", "relate", "unrelate"],
            "sentences": False,
        },
        "snapshot": {"restore": True},
        "views": {"count": 1},
        "doors": {"takes": True, "doors": list(doors or [])},
    }
