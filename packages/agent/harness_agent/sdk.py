"""harness.sdk.Ghost (alias Agent): Ghost Bots in Python, one to one with `the-harness ghost`.

    from harness.sdk import Ghost
    work = Ghost.new("work", name="工作助手")
    work.say("Remember that PRs are in English")     # into its main conversation; the answer
    work.say("and tidy the notes", wait=False)       # {"chat", "message_id"}
    work.stop()                                      # what it is doing for the conversation, as Esc does
    Ghost("work").memory()

Ghost() (or Agent()) with no id is the current Ghost Bot (or the only one); with several and
none chosen it raises, as a script does: nothing is guessed."""
from harness_agent.memory import state
from harness_agent.memory.state import Identity


class Ghost:
    def __init__(self, id=None):
        self._identity = Identity(state.resolve(id), create=False)

    def __repr__(self):
        return f"Ghost({self.id!r})"

    @property
    def id(self) -> str:
        return self._identity.id

    @property
    def name(self) -> str:
        return self._identity.name

    @property
    def folder(self):
        return self._identity.directory

    @property
    def fingerprint(self) -> str:
        return self._identity.fingerprint

    @classmethod
    def new(cls, id=None, *, name=None, **chosen) -> "Agent":
        """A new identity (harness agent new), with an `id`, a `name` or both. What else can be chosen is what every frontend asks for: `text`, who it is: its world begins with it as the first record
        of its memory; `persona`, {choice: value}, a draft of that; `model`; `workspace`, a folder it works in; `limit`, dollars in 24 hours; `avatar_preset`; and `work_directory`, where its world is
        from then on: the whole path of a folder that is empty or not there yet."""
        from harness_agent.frontends import make

        if unknown := set(chosen) - {"text", "persona", "lang", "model", "reasoning_effort", "workspace", "limit", "avatar_preset", "work_directory"}:
            raise TypeError(f"a new agent has no {', '.join(sorted(unknown))}")
        given = {key: str(value) if key in ("workspace", "work_directory") else value for key, value in chosen.items() if value is not None}
        return cls(make("identity", {"action": "new", "id": id, "name": name} | given)["identity"])

    @staticmethod
    def list() -> list:
        """The identities: [{id, name, folder, current}]."""
        names = state.identities()
        # As an identity is resolved when none is named: the chosen one, else the only one
        # (the list marked none until `agent use` had been run once).
        chosen = state.current() or (names[0] if len(names) == 1 else None)
        return [{**Identity(name, create=False).to_dict(), "current": name == chosen} for name in names]

    @staticmethod
    def use(id) -> None:
        """Make `id` the current identity (harness agent use)."""
        state.use(id)

    def rename(self, name) -> None:
        """Change the display name, to one that no other agent has; the id stays."""
        from harness_agent.identity.creation import wrong_name

        if problem := wrong_name(name, besides=self.id):
            raise problem
        self._identity.rename(name)

    def delete(self) -> None:
        """Remove this identity, its world with its conversations and its memory, and its key pair."""
        state.delete(self.id)

    def usage(self, range="today", *, start=None, end=None, week=False) -> dict:
        """What it spent over a stretch: `range` today, week (the last 7 days) or month (the
        last 30), or the days `start` to `end` (YYYY-MM-DD). {identity, range, start, end,
        cost_usd, plan_usd, seconds, calls: {total, priced, plan, unpriced}, days: [{date,
        cost_usd, calls, ...}], by_chat: [{chat, title, cost_usd, calls}], by_task: [{kind, id,
        title, cost_usd, calls}], by_model, today: {cost_usd, calls, ...}, quota: as
        quota()} (harness usage, /usage). The lists are empty when nothing was spent."""
        return self._client().usage(week, range, start, end)

    def quota(self, **change) -> dict:
        """The quota of its model, one for all it does: {limit: the dollars at list prices it may use in 24
        hours (None: no limit), left: 0 to 100, next: when the model can execute again (None: now)}.
        `limit=DOLLARS` or None sets the limit, `fill=True` fills it up (harness usage --limit, --fill)."""
        return self._client().quota(**change)

    def settings(self) -> dict:
        """What holds for it of every setting an identity may have its own value of:
        {values: {"section.key": value}, own: the ones it sets itself, schema: each setting
        as a frontend draws it (title, description, type, choices)} (harness config show --identity ID)."""
        found = self._client().settings()
        return {key: found[key] for key in ("values", "own", "schema")}

    def set(self, key, value) -> dict:
        """Its own value of the setting `key` ("agent.model"); None: the global one again. What holds
        after it, as settings() (harness config set KEY VALUE --identity ID)."""
        found = self._client().set_setting(key, value)
        return {name: found[name] for name in ("values", "own", "schema")}

    def memory(self, text=None, *, node=None, before=None, limit=None) -> dict:
        """The records of its memory, the latest first: {records: [{record: its path, time, and text, or node, cause and result of a trigger}],
        before: what to give for those that follow, None if there are none}. `text`: only those that hold it (harness agent memory)."""
        return self._client().memory(text, node, before, limit)

    def behavior_tree(self) -> list:
        """The nodes of its behavior tree in the order they are walked: [{node: its path, kind, condition, action or children}] (harness agent tree)."""
        return self._client().behavior_tree()

    def blackboard(self) -> dict:
        """What its behavior tree judges by, as it is now: {items: [{what, object, value}], came: the numbers of those that the last tick was
        for} (harness agent blackboard)."""
        return self._client().blackboard()

    def requests(self) -> dict:
        """What waits for the person's consent and what is allowed without: {requests, objects, held, answered} (harness agent requests). The person
        decides in the app or in the terminal chat."""
        return self._client().get("consent")

    def pause(self) -> dict:
        """Stop its world; what is sent to it enters when it goes on. How it is then (harness agent pause)."""
        return self._client().pause()

    def resume(self) -> dict:
        """Let it go on (harness agent resume)."""
        return self._client().resume()

    # Its chats and what runs in them, over the session host: every frontend sees one life.

    def chats(self, *, q=None) -> list:
        """Its conversations, the main one first: [{chat, kind, title, place, thing, updated, unread, busy, preview}] (harness sessions). `q`: those
        whose title or messages hold that text (each with `match`, where it was found)."""
        return self._client().chats(q)

    def choose_model(self, model=None, *, effort=None) -> list:
        """The entry of the model list it uses from now on, with the reasoning effort `effort`; None: the one of its settings again."""
        return self._client().choose_model(model, effort)

    def chat(self, chat="main", *, after=0) -> dict:
        """A chat's record after the number `after` and the reply being written there:
        {chat, meta, records: [{seq, event, time, ...}], live: None | {job, text, reasoning, since}}."""
        return self._client().chat(chat, after)

    def attach(self, path, *, chat="main") -> dict:
        """Keep a file of this computer for a message of the chat: {id, name, size, type}."""
        return self._client().attach(path, chat)

    def say(self, text, *, chat="main", wait=True, timeout=900, files=()) -> dict:
        """Send it a message. With `wait` what it sent in the conversation until all was over that the message led to: {identity,
        session, answer: None if it sent nothing, messages} (`interrupted` when it was stopped); without, {chat, message_id} at once, or
        {chat, queued} while its world is stopped. `chat` can be "branch:" and the `id` of a message (`chat`): what is said begins a branch from
        that one (harness agent branch). `files`: paths here, sent with the message, which is not waited for then."""
        if files:
            return self._client().say(text, chat, False, timeout, files)
        return self._client().say(text, chat, wait, timeout)

    def stop(self, chat="main") -> dict:
        """Stop what it is doing for a conversation: {stopped, stopping}."""
        return self._client().stop(chat)

    # Over the session host, one to one with harness library, calendar and channels.

    def _client(self):
        from harness_agent.frontends import Client

        return Client(self.id)

    def calendar(self, start=None, end=None, *, q=None) -> dict:
        """Its calendar between two times (this week by default; any stretch): {start, end,
        entries: [{id, title, start, end, kind, by, who, outcome, refused, planned, missed, ...}],
        paused} (harness calendar list). `q`: only the entries whose title or note holds
        that text (without start and end: a year back to a year ahead). An entry put at a time
        that had passed already is `missed`: nothing is woken for it."""
        return self._client().calendar(start, end, q)

    def calendar_add(self, title, at, *, until=None, kind="task", repeat=None, note="") -> dict:
        """Put an entry on its calendar (harness calendar add); the week after it."""
        return self._client().calendar_change("add", title=title, at=at, until=until, kind=kind, repeat=repeat,
                                              note=note)

    def calendar_update(self, entry, **changes) -> dict:
        """Change an entry: any of title, at, until (None: no end), kind, repeat, note. The
        week after it; `result` is the entry (harness calendar update)."""
        return self._client().post("calendar", {"action": "update", "id": entry, **changes})

    def calendar_move(self, entry, at, *, until=None) -> dict:
        return self._client().calendar_change("move", id=entry, at=at, until=until)

    def calendar_remove(self, entry) -> dict:
        """Take an entry off the calendar; calendar_restore puts it back."""
        return self._client().calendar_change("remove", id=entry)

    def calendar_restore(self, entry=None) -> dict:
        """Put back an entry that was removed (None: the one removed last). It has a new id."""
        return self._client().calendar_change("restore", id=entry)

    @staticmethod
    def channel_kinds() -> list:
        """The kinds of channel the installed packages declare: [{kind, package, name: {en, zh},
        about, fields: [{id, kind, label, help, default, choices}], login, groups,
        admission, messages, things, programs}] (harness channels kinds). Empty when no package provides one: channels
        come from packages (harness install NAME)."""
        from harness_agent.places.channels import kinds

        return list(kinds()[0].values())

    def channels(self, account=None) -> list:
        """Its connections: [{account, object: its path in the world, kind, title, state: connecting | connected |
        not connected | disconnected | unavailable, reason, online, values, admission, people, groups, asking}] (harness channels
        list). With `account`: that one, with its `known_groups` and what its login shows now."""
        return self._client().channels(account)

    def channel_add(self, kind, *, title=None, **values) -> dict:
        """Connect an account of the channel `kind` to this identity (harness channels add):
        `values` are the fields the kind declares (channel_kinds()). Then it logs in as its
        declaration says (channels(account)[0]["login"]). {account, channels: [its row], ...}."""
        return self._client().channel("add", kind=kind, values=values, title=title)

    def channel_set(self, account, **values) -> dict:
        """Change an account's settings (the fields its kind declares); its space starts again."""
        return self._client().channel("set", account=account, values=values)

    def channel_test(self, account) -> dict:
        """Whether a channel account works now: {account, ok, state, groups}; raises
        with what is missing (harness channels test)."""
        return self._client().channel("test", account=account)["result"]

    def channel_disconnect(self, account) -> dict:
        """Disconnect an account; what was said there stays (harness channels disconnect)."""
        return self._client().channel("disconnect", account=account)

    def channel_remove(self, account) -> dict:
        """Remove an account with everything in it, which cannot be undone (harness channels remove)."""
        return self._client().channel("remove", account=account)

    # Taking it with you, one to one with harness agent share, adopt, backup, restore,
    # retire and import (take.py).

    def share(self, to, *, public=False, card=False, confirm=None, **options) -> dict:
        """Share it as a package at `to` (as harness share sends a library), or with `card` a
        Character Card V3 file. `confirm(preview)` sees every text that becomes public first;
        without it nothing is sent ({"needs_consent": True, ...}). The private key and
        credentials never go; a GitHub repository it creates is private unless `public`."""
        from harness_agent.identity import take

        if card:
            return take.share_card(self._identity, to, confirm=confirm)
        return take.share(self._identity, to, public=public, confirm=confirm, **options)

    @classmethod
    def adopt(cls, source, *, id=None) -> "Agent":
        """A new identity (new id, new key) from a shared one or a character card."""
        from harness_agent.identity import take

        return cls(take.adopt(source, id=id)["identity"])

    def backup(self, path, passphrase, *, with_keys=False) -> dict:
        """A full backup at `path` encrypted with `passphrase`: its folder, private key and
        channel credentials; the model keys only `with_keys`."""
        from harness_agent.identity import take

        return take.backup(self._identity, path, passphrase, with_keys=with_keys)

    @classmethod
    def restore(cls, path, passphrase, *, replace=False) -> "Agent":
        """The identity of a backup, restored here; log in to its channels again."""
        from harness_agent.identity import take

        return cls(take.restore(path, passphrase, replace=replace)["identity"])

    def retire(self) -> dict:
        """Stop it on this computer after it moved; opening it here then says so."""
        from harness_agent.identity import take

        return take.retire(self._identity)

    @classmethod
    def unretire(cls, id) -> dict:
        """Re-enable a retired identity on this computer."""
        from harness_agent.identity import take

        return take.unretire(Identity(state.resolve(id, allow_retired=True), create=False))

    @classmethod
    def import_from(cls, kind, folder=None, *, id=None) -> "Ghost":
        """A new Ghost Bot from an OpenClaw workspace or a Hermes profile: its name and who it is."""
        from harness_agent.identity import take

        return cls(take.import_from(kind, folder, id=id)["identity"])


# Equivalent alias: `from harness.sdk import Ghost` and `from harness.sdk import Agent` are identical.
Agent = Ghost
