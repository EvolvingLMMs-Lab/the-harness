"""The resident life of every identity, held by the session host (the agent package's background service): an identity is not an app that opens
and closes but goes on, and the terminal, the command line, the Python API, the app and chat channels all attach to it.

    Service      background(server): starts a Life for each identity, keeps the host up while one is alive (keep_alive), closes them
                 when the host stops.
    Life         what holds the world of one identity (`life_world`) and connects it with what is outside: the frontends, the places it is
                 connected to (channels, folders, the Commons), the sources of its subscriptions, and the model.

All that happens in the world comes from there by the App, as external events, or from its clock; a thread, the loop of the life, has each
occur, one after another. What the Agent makes of it is decided in the world (`harness_agent.agent`), and the model executes there only when a
node wakes it.

Whoever runs it can pause it: then the world is stopped, and what is sent to it meanwhile enters when it goes on. It is stopped in the same way while there
is no model that can execute."""

from __future__ import annotations

import base64
import inspect
import json
import queue
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

from harness.sdk import Problem
from harness_agent.memory.activity import Activity
from harness_agent.memory.state import Identity, IdentityError, agents_root, first, identities, read, release, save
from harness_agent.places import channels as channels_module
from harness_agent.places import places as places_module
from harness_agent.places.chats import MAIN, Chats
from harness_agent.places.commons import CommonsSpace
from harness_agent.places.feeds import DEFAULT_INTERVAL_SECONDS
from harness_agent.runtime.life_calendar import LifeCalendar
from harness_agent.runtime.life_chat import LifeChat
from harness_agent.runtime.life_feeds import LifeFeeds
from harness_agent.runtime.life_group_chat import COMMONS, LifeGroupChat
from harness_agent.runtime.life_showcase import LifeShowcase
from harness_agent.runtime.life_tasks import LifeTasks
from harness_agent.runtime.life_world import NO_MODEL, UNFIT_MODEL, _LifeWorldMixin
from harness_agent.runtime.world_exchange import Exchange
from harness_agent.world.model import open_model

CLOSING = 5.0  # seconds that closing waits for what the loop is doing
COMMONS_POLICIES = ("do", "ask", "off")
_POLICY_OF = {"off": "off", "learn": "ask", "do": "do"}  # by the setting `spaces.commons.proactive`


def resolve_chat_model_settings(
    identity,
    meta: dict | None = None,
    *,
    directory=None,
) -> tuple[str | None, str | None, dict[str, str]]:
    """Canonical 3-tier SSOT resolver for a chat's effective ``(model, effort, model_options)``:
    Chat override -> Identity default -> Global default.

    - ``effective_model``: ``chat_model or identity.model_entry()`` (``None`` for global default).
    - ``effective_effort``:
        1. chat ``meta["effort"]`` if set (including ``"default"``), else
        2. ``""`` if the chat explicitly switched to a different model than the identity's effective model, else
        3. ``identity.model_effort()`` if set (including ``"default"``), else
        4. global ``model.reasoning_effort`` if valid for the effective model (else ``None`` / ``""``).
    - ``effective_options``:
        - if chat switched models: chat ``meta["model_options"]`` filtered against effective model;
        - else: base (``identity.model_options()`` if identity sets its own ``agent.model``, else
          ``{**global_model_options, **identity.model_options()}``) overlaid with chat ``meta["model_options"]``,
          filtered via ``model_list.filter_model_options``.
    """
    from harness.sdk import Settings, data as harness_data, model_list, providers

    meta = meta if isinstance(meta, dict) else {}
    base_dir = directory if directory is not None else harness_data()

    chat_model_raw = str(meta.get("model") or "").strip() or None
    id_model_raw = str(identity.model_entry() or "").strip() if hasattr(identity, "model_entry") else ""
    id_model_raw = id_model_raw or None
    effective_model = chat_model_raw or id_model_raw

    identity_entry = None
    effective_entry = None
    try:
        identity_entry = model_list.resolve_entry(base_dir, id_model_raw)
        effective_entry = identity_entry if not chat_model_raw else model_list.resolve_entry(base_dir, effective_model)
    except Exception:
        identity_entry = None
        effective_entry = None

    chat_switched_model = False
    if chat_model_raw:
        if identity_entry and effective_entry and identity_entry.get("id") and effective_entry.get("id"):
            chat_switched_model = effective_entry["id"] != identity_entry["id"]
        elif id_model_raw:
            chat_switched_model = chat_model_raw != id_model_raw
        else:
            chat_switched_model = True

    global_model_settings: dict = {}
    try:
        global_model_settings = dict((Settings(base_dir).get().get("model") or {}))
    except Exception:
        global_model_settings = {}

    chat_effort = str(meta.get("effort") or "").strip() or None
    id_effort = identity.model_effort() if hasattr(identity, "model_effort") else None
    if chat_effort:
        effective_effort: str | None = chat_effort
    elif chat_switched_model:
        effective_effort = ""
    elif id_effort:
        effective_effort = id_effort
    else:
        g_eff = str(global_model_settings.get("reasoning_effort") or "default").strip()
        if not g_eff or g_eff == "default":
            effective_effort = None
        else:
            levels = list((effective_entry or {}).get("efforts") or ())
            is_acp = bool(effective_entry and providers.is_agent(effective_entry.get("provider")))
            if effective_entry is not None and (levels or is_acp) and g_eff not in levels:
                effective_effort = ""
            else:
                effective_effort = g_eff

    chat_opts = meta.get("model_options") if isinstance(meta.get("model_options"), dict) else {}
    id_opts = identity.model_options() if hasattr(identity, "model_options") else {}
    global_opts = (
        global_model_settings.get("model_options")
        if isinstance(global_model_settings.get("model_options"), dict)
        else {}
    )

    if chat_switched_model:
        merged_opts = dict(chat_opts)
    else:
        base_opts = dict(id_opts) if id_model_raw else {**global_opts, **id_opts}
        merged_opts = {**base_opts, **chat_opts}

    if effective_entry is not None:
        effective_options = model_list.filter_model_options(effective_entry, merged_opts)
    else:
        effective_options = {
            str(k).strip(): str(v).strip()
            for k, v in merged_opts.items()
            if str(k).strip() and v is not None and str(v).strip() not in ("", "default")
        }

    return effective_model, effective_effort, effective_options


class Life(_LifeWorldMixin):
    """One identity's life (see the module).

    `model(name, effort=, model_options=)` gives the model of an entry of the model list, None for the default one. `model_state(name)` says
    why it cannot execute in a world, `NO_MODEL` or `UNFIT_MODEL`, and "" if it can. `ask` is asked in place of the model that is configured
    (`harness_agent.agent.wake.Ask`)."""

    def __init__(self, identity: Identity, *, model: Callable[..., Any] | None = None, model_state: Callable[[str | None], str] | None = None,
                 ask: Any = None, clock: Callable[[], float] = time.time, commons_space: CommonsSpace | None = None, feed_fetcher: Any = None):
        self.identity, self.clock, self.commons_space = identity, clock, commons_space
        self.model_factory, self._model_state, self.given_ask = model, model_state, ask
        # What lets a model execute, and its quota. It is given to the world.
        self.world_model = open_model(identity, clock=clock)
        self.chats = Chats(identity)  # the files of the messages, the model chosen in the main conversation, and what tells the frontends
        self.state_path = identity.directory / "life-state.json"
        self._saved = read(self.state_path, {})
        self.paused = bool(self._saved.get("paused"))
        self.paused_since = self._saved.get("paused_since") or (clock() if self.paused else None)
        (self.world_model.pause if self.paused else self.world_model.resume)()
        self.inbox: queue.Queue[tuple | None] = queue.Queue()
        self.places: dict[str, Any] = {}
        self.channel_kinds: dict[str, Any] = {}  # place -> what its channel declares (channels.py)
        self.logged_in: dict[str, bool] = {}  # channel account -> whether its login stands
        self.closing = threading.Event()
        self.alive = False
        self._loop_thread_ident: int | None = None
        self._loop_rearm_pending = threading.Event()
        self.activity = Activity(self)
        self.calendar = LifeCalendar(self)
        self.world_chat = LifeChat(self)
        self.group_chat = LifeGroupChat(self)
        self.feeds = LifeFeeds(self, feed_fetcher)
        self.showcase = LifeShowcase(self)
        self.world_tasks = LifeTasks(self)
        self._init_world()
        self.when_world_goes_on(self.group_chat.catch_up)
        self.when_world_goes_on(self._bring_over)
        self.when_world_goes_on(self._look_at_shared_feeds)
        if commons_space is not None:
            commons_space.register_feed_listener(identity.id, self._on_shared_feed_items)

    def start(self) -> None:
        self.identity.live()
        self.alive = True
        self._open_world()
        for row in places_module.load(self.identity):
            self._open_place(row)
        self._loop_thread = threading.Thread(target=self._loop, name=f"life-{self.identity.id}", daemon=True)
        self._loop_thread.start()

    def _bring_over(self) -> None:
        """What earlier versions kept in files of the identity comes into the world, once."""
        self.calendar.bring_over()
        self.feeds.bring_over()
        self.showcase.bring_over()
        self.showcase.catch_up()

    def close(self) -> None:
        self.closing.set()
        self.inbox.put(None)
        loop = getattr(self, "_loop_thread", None)
        if loop is not None and loop.is_alive() and loop is not threading.current_thread():
            loop.join(CLOSING)

        def leave_commons() -> None:
            if self.commons_space is not None:
                self.commons_space.unregister_feed_listener(self.identity.id)
                self.commons_space.unregister_member(self.identity.id)

        self.alive = False
        for step in (*(place.close for place in list(self.places.values())), leave_commons, self._close_world, self.chats.notify, self._persist,
                     self.chats.close, lambda: release(self.identity)):
            try:
                step()
            except Exception:
                traceback.print_exc()

    def _persist(self) -> None:
        # The file has more of earlier versions, which stays as it is.
        self._saved |= {"paused": self.paused, "paused_since": self.paused_since}
        save(self.state_path, self._saved)

    # Whoever runs the world.

    def pause(self) -> None:
        """Stop the world, and what the model is doing in it, until `resume`."""
        if not self.paused:
            self.paused_since = self.clock()
        self.paused = True
        self._persist()
        self.world_model.pause()
        self._go_on_or_stop()
        self._rearm_loop()

    def resume(self) -> None:
        since, self.paused, self.paused_since = self.paused_since, False, None
        self._persist()
        self.world_model.resume()
        if since is not None and (now := self.clock()) > since:
            self.activity.log(kind="paused", title="paused", start=since, end=now, who="owner")
        self._go_on_or_stop()
        self._rearm_loop()

    # The model.

    def _chosen_model(self) -> tuple[str | None, str | None, dict[str, str]]:
        """The entry of the model list, the effort and the options that hold for this agent."""
        return resolve_chat_model_settings(self.identity, self.chats.meta(MAIN))

    def model_state(self) -> str:
        """Why no model can execute here now, "" if one can."""
        return "" if self._model_state is None else self._model_state(self._chosen_model()[0])

    def _model(self) -> Any:
        """The model that is configured now."""
        eff_model, eff_effort, eff_options = self._chosen_model()
        takes = inspect.signature(self.model_factory).parameters
        if (eff_model is not None or eff_effort is not None or eff_options) and takes:
            extra = {}
            if eff_effort is not None and "effort" in takes:
                extra["effort"] = eff_effort
            if "model_options" in takes:
                if eff_options:
                    extra["model_options"] = eff_options
                elif eff_model is not None or eff_effort is not None:
                    extra["model_options"] = {}
            return self.model_factory(eff_model, **extra)
        return self.model_factory()

    def _explained(self, error: BaseException) -> dict[str, str]:
        """Why the model failed and what to do, in the words of the first run (onboarding.refused): the key refused, no credit, no such model,
        no connection, an agent not signed in or at its plan's limit."""
        from harness.sdk import data, model_list, onboarding, problems

        found = error if isinstance(error, Problem) else None
        if found is None:
            try:
                entry = model_list.select(data(), self._chosen_model()[0], native=True)
            except (ValueError, OSError):
                entry = None
            found = onboarding.refused(entry, onboarding.source_name(entry["provider"]), error) if entry else problems.explain(error)
        return found.as_dict()

    def choose_model(self, model: str | None, effort: str | None, options: dict[str, Any] | None) -> None:
        """The model for the main conversation, which is the one of the Agent; None for that of the identity or of the computer."""
        from harness.sdk import data, model_list

        try:
            entry = model_list.select(data(), str(model) if model else self.identity.model_entry(), native=True)
        except ValueError as error:
            raise Problem(str(error), "the model list has the entries (the-harness model, Settings > Model)", code="no_model") from None
        efforts = list((entry or {}).get("efforts") or ())
        if effort and effort != "default" and efforts and effort not in efforts:
            raise Problem(f"{(entry or {}).get('name') or model} has no effort {effort!r}", f"its efforts are {', '.join(efforts)}", code="no_effort")
        try:
            clean = model_list.validate_model_options(entry, options)
        except ValueError as error:
            raise Problem(str(error), "choose one of the model's declared option values", code="no_model_option") from None
        self.chats.update(MAIN, model=entry["id"] if entry and model else None, effort=effort or None, model_options=clean or None)
        self.model_changed()

    def model_changed(self) -> None:
        """Another model may be configured: the world is looked at, and the frontends."""
        self.problem = None
        self._rearm_loop()
        self.chats.notify()

    # What the frontends are shown.

    @property
    def busy(self) -> list[str]:
        """The conversations to which a wake that goes on belongs."""
        return sorted(self.world_chat.replying())

    def executing(self) -> bool:
        """Whether the model is awake in the world, for whatever."""
        return self._executions is not None and bool(self._executions.wakes)

    def state(self) -> str:
        """In one word how it is: `why_stopped`, "out of quota", "not open", or "running"."""
        if self.world is None:
            return "not open"
        return self.why_stopped() or ("running" if self.world_model.remaining().left else "out of quota")

    def status(self) -> dict[str, Any]:
        budget_ok = self.identity.budget_available()
        try:
            workspace = self.identity.workspace_snapshot()
        except (OSError, ValueError):
            workspace = None
        commons = self.commons_space
        return {"identity": self.identity.id, "name": self.identity.name, "alive": self.alive, "paused": self.paused, "state": self.state(),
                "problem": self.problem, "busy": self.busy, "stopping": [chat for chat in self.busy if self.world_chat.stopping(chat)],
                "places": [place.describe() for place in self.places.values()], "workspace": workspace, "presence": self.identity.presence(),
                "entering": len(self.entering()), "budget_available": budget_ok,
                "spent_today": self.identity.account().day()["cost_usd"] if budget_ok else None, "quota": self.world_model.change(),
                "showcase_count": self.showcase.count(), "feeds_count": len(self.feeds.list()) + (len(commons.feeds.list()) if commons is not None else 0),
                "commons_rooms": len(commons.list_rooms()) if commons is not None else 0}

    # The places.

    def _open_place(self, row: dict[str, Any]) -> None:
        try:
            from agent_space.identity import KeyPair  # the identity signs in a space as itself

            stored = read(self.identity.root / ".keys" / f"{self.identity.id}.json", None)
            key = KeyPair(base64.b64decode(stored["seed"])) if stored else None
        except Exception:
            key = None
        place = places_module.open_place(row, self.tell, key=key, folder=str(self.identity.directory))
        self.places[row["id"]] = place
        if row.get("channel"):
            # The verbs and events of its channel, as the package that provides it declares them.
            self.channel_kinds[row["id"]] = channels_module.declared(row["channel"])
        place.start()

    def connect(self, kind: str, **fields: Any) -> dict[str, Any]:
        """Connect a new place now, and from now on."""
        row = places_module.add(self.identity, kind, **fields)
        self._open_place(row)
        self.chats.notify()
        return row

    def project(self, folder) -> dict:
        """The place of the project `folder` (a path): the one that is connected already, or
        the folder connected now under its own name. What "Open folder" does."""
        path = Path(str(folder or "")).expanduser()
        if not str(folder or "").strip() or not path.is_dir():
            raise Problem(f"there is no folder {str(folder or '')!r}", "give the path of a folder that exists",
                          code="no_folder")
        path = path.resolve()
        for found in self.places.values():
            if found.kind == "folder" and Path(found.row["folder"]).resolve() == path:
                return found.row
        rows = places_module.load(self.identity)
        return self.connect(
            "folder",
            id=places_module.project_id(rows, path),
            title=path.name,
            folder=str(path),
        )

    def ssh_project(self, host, folder="~", *, user=None, port=None, title=None) -> dict:
        """Connect a remote SSH project (or return the existing one for the same target + path)."""
        from harness.sdk import ssh as harness_ssh

        try:
            spec = harness_ssh.normalize_spec(host, user=user, port=port, folder=folder)
        except ValueError as err:
            raise Problem(str(err), "enter a host name to connect over SSH", code="no_ssh_host") from None
        raw_host = spec["host"]
        raw_user = spec.get("user") or ""
        norm_port = spec.get("port")
        remote_path = spec["folder"]
        target = spec["target"]
        for found in self.places.values():
            if found.kind == "ssh" and found.row.get("target") == target \
                    and found.row.get("folder") == remote_path and found.row.get("port") == norm_port:
                return found.row
        rows = places_module.load(self.identity)
        leaf = remote_path.replace("\\", "/").rstrip("/").split("/")[-1] if remote_path not in ("~", "/") else remote_path
        label = str(title or "").strip() or (f"{leaf} @ {target}" if leaf else target)
        return self.connect("ssh", id=places_module.ssh_project_id(rows, raw_host, remote_path),
                            title=label, host=raw_host, user=raw_user, port=norm_port, folder=remote_path)

    def reorder_places(self, order) -> list[dict]:
        """Persist and apply a custom order for project places (`folder`/`ssh`)."""
        rows = places_module.reorder(self.identity, order)
        ordered = {}
        for row in rows:
            pid = row.get("id")
            if pid in self.places:
                ordered[pid] = self.places[pid]
        for pid, place in self.places.items():
            if pid not in ordered:
                ordered[pid] = place
        self.places = ordered
        return rows

    def disconnect(self, place: str) -> None:
        found = self.places.pop(place, None)
        if found is not None:
            found.close()
        self.channel_kinds.pop(place, None)
        self.logged_in.pop(place, None)
        places_module.remove(self.identity, place)
        self.chats.notify()

    def reconnect(self, place, **changes) -> dict:
        """Connect a place again with `changes` to what is kept of it (a channel account
        whose settings changed: its space starts again and reads them)."""
        rows = places_module.load(self.identity)
        row = next((row for row in rows if row["id"] == place), None)
        if row is None:
            raise ValueError(f"no place {place!r}")
        row.update(changes)
        places_module.store(self.identity, rows)
        found = self.places.pop(place, None)
        if found is not None:
            found.close()
        self.logged_in.pop(place, None)
        self._open_place(row)
        return row

    def tell(self, place: str | None, entry: dict[str, Any]) -> None:
        """What a place pushed (a space's record entry, a folder's change, an outcome)."""
        self.inbox.put(self.world_chat.handed_over(place, entry))

    def _own(self, place, entry) -> bool:
        """Its own messages and what its own actions caused never trigger its reactions."""
        found = self.places.get(place)
        presence = getattr(found, "presence", None)
        return presence is not None and entry.get("source") == f"presence/{presence}"

    def _event(self, place: str | None, entry: dict[str, Any]) -> None:
        """What a place pushed that is not the message of a participant. No component of the App has the changes of a folder, or that a
        platform is there or not or asks for a login: they do not reach the world."""
        kind, data = entry.get("type") or "", entry.get("data") if isinstance(entry.get("data"), dict) else {}
        if place == COMMONS and self.commons_space is not None:
            if kind == "place.online" and (presence := getattr(self.places.get(COMMONS), "presence", None)):
                self.commons_space.bind_presence(presence, self.identity.id, self.identity.name)
            self.group_chat.takes(entry)
        channel = self.channel_kinds.get(place) or {}
        if channel.get("owner") and kind == channel["owner"]["bound"] and place in self.places:
            rows = places_module.load(self.identity)
            for row in rows:
                if row["id"] == place:
                    row["owner"] = self.places[place].row["owner"] = str(data.get("user"))
            places_module.store(self.identity, rows)
        if isinstance(login := channel.get("login"), dict) and kind == login.get("online"):
            self.logged_in[place] = bool(data.get("online"))
        elif kind == "place.offline" and "login" in str(data.get("reason") or "").lower():
            self.logged_in[place] = False
        if channel:
            self.chats.notify()

    # The loop: a thread that sleeps until something comes in or is due.

    def _loop(self) -> None:
        self._loop_thread_ident = threading.get_ident()
        while not self.closing.is_set():
            self._look()
            due = self._next_due()
            try:
                item = self.inbox.get(timeout=None if due is None else min(max(0.0, due - self.clock()), threading.TIMEOUT_MAX))
            except queue.Empty:
                continue
            if item is None or self.closing.is_set():
                return
            self._look()  # what was due before it came is done before
            try:
                self._loop_item(*item)
            except Exception:
                traceback.print_exc()

    def _look(self) -> None:
        try:
            self._world_look()
            if not self._world_stopped:
                if self.commons_space is not None:
                    self.commons_space.poll_feeds_if_due(self.clock())
                self.feeds.look_if_due(self.clock())
        except Exception:
            traceback.print_exc()

    def _loop_item(self, what: str, *given: Any) -> None:
        if what == "rearm":
            self._loop_rearm_pending.clear()
        elif what == "world_touched":
            self._world_touch_told.clear()
            self._world_changed()
        elif what == "in_turn":
            given[0]()
        elif what == "world_event":
            self._world_item(*given)
        elif what == "event":
            self._event(*given)
        elif what == "feed_items":
            self.feeds.shared_items(*given)

    def _rearm_loop(self) -> None:
        """Have the loop find out anew how long it can sleep."""
        if threading.get_ident() != self._loop_thread_ident and not self._loop_rearm_pending.is_set():
            self._loop_rearm_pending.set()
            self.inbox.put(("rearm",))

    def _next_due(self) -> float | None:
        now = self.clock()
        found = [self._next_world_due(now)]
        if not self._world_stopped:
            found += [due for due in self.feeds.next_due() if due > now]
            for feed in [] if self.commons_space is None else self.commons_space.feeds.list():
                if (last := feed.get("last_checked")) is not None:
                    found.append(float(last) + float(feed.get("interval_seconds") or DEFAULT_INTERVAL_SECONDS))
        return min((due for due in found if due is not None and due > now), default=None)

    # The Commons, the platform of this computer.

    def attach_commons(self, commons_space: CommonsSpace, *, connect_place: bool = True) -> None:
        if self.commons_space is not None and self.commons_space is not commons_space:
            self.commons_space.unregister_feed_listener(self.identity.id)
            self.commons_space.unregister_member(self.identity.id)
        self.commons_space = commons_space
        commons_space.register_feed_listener(self.identity.id, self._on_shared_feed_items)
        presence = self.identity.presence() or {}
        commons_space.register_member(self.identity.id, self.identity.name, presence=str(presence.get("text") or ""), online=True)
        if connect_place and commons_space.address and COMMONS not in self.places:
            self._open_place({"id": COMMONS, "kind": "space", "title": "Commons", "address": commons_space.address,
                              "proactive": "off" if self.commons_policy() == "off" else "do"})

    def _on_shared_feed_items(self, items: list[dict[str, Any]]) -> None:
        if items and not self.closing.is_set():
            self.inbox.put(("feed_items", items))

    def _look_at_shared_feeds(self) -> None:
        if self.commons_space is not None:
            self.feeds.shared_are({feed["url"] for feed in self.commons_space.feeds.list()})

    def commons_policy(self) -> str:
        """The setting of this identity for the Commons: `do`, `ask` or `off`."""
        entry = (self.identity.settings_section("spaces") or {}).get(COMMONS)
        entry = entry if isinstance(entry, dict) else {}
        policy = str(entry.get("policy") or "").strip().lower()
        return policy if policy in COMMONS_POLICIES else _POLICY_OF.get(str(entry.get("proactive") or "").strip().lower(), "do")

    def set_commons_policy(self, policy: str) -> str:
        clean = str(policy or "").strip().lower()
        if clean not in COMMONS_POLICIES:
            raise ValueError(f"commons policy must be one of {', '.join(COMMONS_POLICIES)}")
        self._set_commons({"policy": clean, "proactive": "off" if clean == "off" else "do"})
        return clean

    def sync_commons_proactive(self, value: str | None) -> str:
        """`spaces.commons.proactive` was written; None: it was removed."""
        if value is not None and value not in places_module.PROACTIVE:
            raise ValueError(f"proactive policy must be one of {', '.join(places_module.PROACTIVE)}")
        self._set_commons({} if value is None else {"proactive": value, "policy": _POLICY_OF[value]})
        return self.commons_policy()

    def _set_commons(self, given: dict[str, str]) -> None:
        spaces = dict(self.identity.settings_section("spaces") or {})
        kept = {name: value for name, value in (spaces.get(COMMONS) or {}).items() if name not in ("policy", "proactive")}
        spaces[COMMONS] = kept | given
        self.identity.set_section("spaces", {name: row for name, row in spaces.items() if row})
        if isinstance(row := getattr(self.places.get(COMMONS), "row", None), dict):
            row["proactive"] = given.get("proactive", "do")


class Service:
    """The agent package's background service in the session host (extensions.background)."""

    def __init__(self, server):
        self.server = server
        self.lives = {}
        self.errors: dict[str, str] = {}
        self._lock = threading.Lock()
        self._name_locks: dict[str, threading.RLock] = {}
        self._commons: CommonsSpace | None = None
        self.exchange = Exchange(self.running)

    def get_commons(self) -> CommonsSpace:
        """Lazily start and return the host-wide zero-config local multi-agent Commons space."""
        with self._lock:
            if self._commons is None:
                root = agents_root().parent / "commons"
                space = CommonsSpace(root)
                try:
                    space.start()
                except Exception:
                    pass
                self._commons = space
            return self._commons

    def _lock_for(self, name: str) -> threading.RLock:
        with self._lock:
            lock = self._name_locks.get(name)
            if lock is None:
                lock = threading.RLock()
                self._name_locks[name] = lock
            return lock

    def active(self) -> list[Life]:
        """Snapshot of currently registered Life instances (safe for concurrent iteration)."""
        with self._lock:
            return list(self.lives.values())

    def running(self, name) -> Life | None:
        """The life of an identity if it runs; unlike `life` this starts none."""
        with self._lock:
            life = self.lives.get(name)
        return life if life is not None and life.alive else None

    def make(self, identity) -> Life:
        from harness.sdk import chat_model as named, first as provided
        from harness_agent.cli import model_config, model_ready

        models = {}

        def chat_model(name=None, effort=None, model_options=None):
            """The model of the entry `name` (None: the identity's choice now), with the
            reasoning effort `effort` and `model_options` when given. One is kept for each
            configuration. An agent that runs its own turns is only named (AgentChoice)."""
            config = model_config(name or identity.model_entry(), effort=effort, model_options=model_options)
            key = json.dumps(config, sort_keys=True, default=str)
            if key not in models:
                models[key] = named(config)
            return models[key]

        def model_state(name=None) -> str:
            name = name or identity.model_entry()
            if not model_ready(name):
                return NO_MODEL
            config = model_config(name)
            if config.get("backend") != "acp":
                return ""
            has_only_ours = provided("has_only_given_tools")
            return "" if has_only_ours is not None and has_only_ours(config.get("agent")) else UNFIT_MODEL

        life = Life(identity, model=chat_model, model_state=model_state, commons_space=self.get_commons())
        self.exchange.connect(life)
        return life

    def start(self) -> None:
        from harness_agent.memory import sources as sources_mod
        from harness_agent.runtime.recover import heal_identity

        first()  # a new user has the identity `default` from the first start on
        try:
            app_dir = getattr(getattr(self.server, "app", None), "directory", None)
            sources_mod.migrate_legacy_identity_sources(Path(app_dir) if app_dir else None)
        except Exception as error:
            print(json.dumps({"warn": f"skill source migration skipped: {error}"}), flush=True)
        for name in identities():
            try:
                identity = Identity(name, create=False)
                if (identity.directory / "retired.json").exists():
                    continue
                self.life(name)
            except IdentityError as error:
                self.errors[name] = str(error)
                print(json.dumps({"agent": name, "not_started": str(error)}), flush=True)
            except Exception as error:
                # Isolate a single broken identity so it never brings down the whole agent
                # background service, and attempt one safe deterministic self-heal first.
                folder = agents_root() / name
                healed = heal_identity(folder)
                if healed:
                    try:
                        self.life(name)
                        print(json.dumps({"agent": name, "healed": healed}), flush=True)
                        continue
                    except Exception as retry_error:
                        error = retry_error
                reason = f"{type(error).__name__}: {error}"
                self.errors[name] = reason
                print(json.dumps({"agent": name, "not_started": reason, "healed": healed}), flush=True)

    def life(self, name) -> Life:
        with self._lock_for(name):
            with self._lock:
                life = self.lives.get(name)
            if life is None or not life.alive:
                identity = Identity(name, create=False)
                life = self.make(identity)
                try:
                    life.start()
                    life.attach_commons(self.get_commons())
                except BaseException:
                    if life.alive:
                        try:
                            life.close()
                        except Exception:
                            pass
                    else:
                        try:
                            life.chats.close()
                        except Exception:
                            pass
                    raise
                with self._lock:
                    self.lives[name] = life
                    self.errors.pop(name, None)
                try:
                    from harness_app.update import reconcile_self_update_guard

                    reconcile_self_update_guard(self.server)
                except Exception:
                    pass
            return life

    def close_life(self, name) -> None:
        """Close and unregister the Life instance for `name` atomically."""
        with self._lock_for(name):
            with self._lock:
                live = self.lives.pop(name, None)
            if live is not None and live.alive:
                live.close()

    def keep_alive(self) -> bool:
        return any(life.alive for life in self.active())

    def close(self) -> None:
        with self._lock:
            names = list(self.lives)
            commons = self._commons
            self._commons = None
        for name in names:
            self.close_life(name)
        if commons is not None:
            try:
                commons.close()
            except Exception:
                pass
