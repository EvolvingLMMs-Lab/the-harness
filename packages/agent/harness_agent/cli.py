"""harness agent: identities and persistent dialogue, independent of the core task CLI.

    harness agent                      chat with the identity in this terminal
    harness agent say "TEXT"           send it a message and print the answer; --no-wait: only send it; --workspace NAME: about that one
    harness agent workspaces           its workspaces; connect PLACE, disconnect NAME, show NAME
    harness agent chats [-q TEXT]      its conversations: the main one, and those on connected platforms
    harness agent branch NUMBER "TEXT"  a branch from a message, begun with TEXT; without a NUMBER the messages with theirs
    harness agent requests             what waits for your consent, and what is allowed (you decide in the app or the terminal chat)
    harness agent stop [--chat CHAT]   stop what it is doing for the conversation (as Esc does)
    harness agent pause | resume       stop its world, and let it go on
    harness agent new [ID] [--name NAME] [--text TEXT | --card FILE]  a new one; new --help lists all there is to choose
    harness agent use ID               the current identity
    harness agent list [-v]            the identities (-v: key fingerprints)
    harness agent about [-v]           this identity
    harness agent rename NAME          its display name (the id stays)
    harness agent delete ID            after listing what goes, and asking
    harness agent tree                 its behavior tree
    harness agent blackboard           what the behavior tree judges by
    harness agent memory [-q TEXT]     the records of its memory
    harness agent share ID --to PLACE  as a package (after showing what becomes public); --card
    harness agent adopt SOURCE         a new identity from a shared one or a character card
    harness agent backup ID            encrypted with a passphrase; restore FILE on another computer
    harness agent retire ID            stop it here after it moved
    harness agent unretire ID          re-enable a retired identity on this computer
    harness agent import openclaw|hermes   bring one over: its name and who it is
    harness usage [--week]             what an identity spent today (and this week)

Each acts on --identity, else the current identity, else the only one; with several and
none chosen a terminal asks and a script fails. `harness agent "TEXT"` is the earlier form
of say and keeps working for one release."""
import argparse
import base64
import json
import os
from pathlib import Path
import sys
from harness.sdk import providers, model_list
from harness.sdk import data
from harness.sdk import chat_model
from harness.sdk import Credentials, Settings
from harness.sdk import Problem, SpendingLimit, agent_text, problems, spending, word
from harness_agent.memory import state
from harness_agent.memory.state import Identity, IdentityError
from harness_agent.sdk import Ghost

COMMANDS = ("say", "new", "use", "list", "about", "rename", "delete", "tree", "blackboard", "memory", "chats", "branch", "requests", "stop", "pause", "resume", "workspaces")
# Taking it with you (take.py).
TAKE = ("share", "adopt", "backup", "restore", "retire", "unretire", "import")
COMMANDS += TAKE


def _role_from_chosen(directory, chosen: dict, *, effort=None, model_options=None) -> dict:
    # A provider's model, or an agent signed in here that runs its own turns (acp:<id>).
    if chosen.get("provider") not in providers.PROVIDERS and not providers.is_agent(chosen.get("provider")):
        raise ValueError("the persistent agent requires an enabled language model")
    advanced = dict(Settings(directory).get()["model"])
    if effort is not None:
        advanced["reasoning_effort"] = "default" if effort in ("", "default") else effort
    # The default effort is a level of the default model: a model that does not have it (an
    # agent's model with other levels or none; a provider's whose levels are known) reasons
    # at its own default instead of being asked for a level it would refuse.
    resolved_effort, levels = advanced.get("reasoning_effort"), list(chosen.get("efforts") or ())
    if resolved_effort and resolved_effort != "default" and resolved_effort not in levels and (
        levels or providers.is_agent(chosen.get("provider"))
    ):
        advanced["reasoning_effort"] = "default"
    raw_opts = model_options if model_options is not None else advanced.get("model_options")
    filtered_opts = model_list.filter_model_options(chosen, raw_opts) if raw_opts else {}
    if filtered_opts:
        advanced["model_options"] = filtered_opts
    else:
        advanced.pop("model_options", None)
    role = providers.model_role(chosen, advanced)
    # What the model list says of it, so that nothing is taken for known that is not.
    return role | ({"images": chosen["images"]} if type(chosen.get("images")) is bool else {})


def model_config(identifier=None, *, effort=None, model_options=None) -> dict:
    """The model role (chat_model's configuration) of the model list's entry `identifier`
    (None: the default model), as the settings stand now."""
    directory = data()
    Credentials(directory).load()
    chosen = model_list.select(directory, identifier, native=True) or providers.load(directory)
    return _role_from_chosen(directory, chosen, effort=effort, model_options=model_options)


def model_ready(identifier=None) -> bool:
    """Whether `identifier` (None: the global default model) resolves to an enabled native
    provider or ACP agent whose required credentials are present right now."""
    directory = data()
    try:
        Credentials(directory).load()
        chosen = model_list.select(directory, identifier, native=True)
    except (model_list.SelectionError, ValueError, OSError):
        return False
    if chosen is None:
        return False
    provider_id = chosen.get("provider")
    if provider_id in providers.PROVIDERS:
        if providers.requires_key(provider_id):
            key_env = providers.PROVIDERS[provider_id].key_env
            if key_env and not str(os.environ.get(key_env) or "").strip():
                return False
    elif not providers.is_agent(provider_id):
        return False
    try:
        _role_from_chosen(directory, chosen)
    except (model_list.SelectionError, ValueError, OSError):
        return False
    return True


def model(identifier=None):
    return chat_model(model_config(identifier))


def interactive() -> bool:
    return sys.stdin.isatty() and sys.stderr.isatty()


def open_identity(name=None) -> Identity:
    """The identity a command acts on (state.resolve): a terminal is asked, a script fails."""
    return Identity(state.resolve(name, ask=state.terminal_choice if interactive() else None), create=False)


def _parser(prog: str = "the-harness ghost"):
    def options(default):
        given = argparse.ArgumentParser(add_help=False)
        given.add_argument("--identity", default=default,
                           help=f"the Ghost Bot identity (default: the current one, {prog} use)")
        given.add_argument("--json", action="store_true", default=default or False, help="print JSON")
        return given
    # Given before the command or after it: the command's parser keeps what came before.
    top, common = options(None), options(argparse.SUPPRESS)
    parser = argparse.ArgumentParser(prog=prog, parents=[top],
                                     description="Ghost Bots (persistent identities) that live on and talk with you, over Harness tasks")
    commands = parser.add_subparsers(dest="command")
    say = commands.add_parser("say", parents=[common], help="send it a message and print what it answers",
                              description="Send TEXT to the identity over the session host, and print what it sends in "
                                          "the conversation until all is over that the message led to.")
    say.add_argument("text")
    say.add_argument("--chat", default="main", help="the chat (default: the main conversation)")
    say.add_argument("--no-wait", action="store_true", help="send it and return at once")
    say.add_argument("--workspace", help="the workspace it is about: its name, folder or path")
    placed = commands.add_parser("workspaces", parents=[common], help="its workspaces: folders, and machines over SSH")
    actions = placed.add_subparsers(dest="action")
    actions.add_parser("list", parents=[common], help="those there are")
    connect = actions.add_parser("connect", parents=[common], help="connect a folder or a machine")
    connect.add_argument("place", help="a folder, HOST:FOLDER or ssh://USER@HOST:PORT/FOLDER")
    connect.add_argument("--title", help="its name (default: the folder's)")
    for action, about in (("disconnect", "disconnect one"), ("show", "the messages about one and its commands")):
        actions.add_parser(action, parents=[common], help=about).add_argument("workspace", help="its name, folder or path")
    chats = commands.add_parser("chats", parents=[common], help="its conversations")
    chats.add_argument("action", nargs="?", default="list", choices=["list"])
    chats.add_argument("-q", "--query", help="those whose title or messages hold this text")
    stop = commands.add_parser("stop", parents=[common], help="stop what it is doing for a conversation")
    stop.add_argument("--chat", default="main", help="the conversation (default: the main one)")
    stop.add_argument("--workspace", help="only what it is doing for that one")
    _new_parser(commands.add_parser("new", parents=[common], help="a new identity"))
    use = commands.add_parser("use", parents=[common], help="choose the current identity")
    use.add_argument("id")
    listed = commands.add_parser("list", parents=[common], help="the identities")
    listed.add_argument("-v", "--verbose", action="store_true", help="also key fingerprints")
    about = commands.add_parser("about", parents=[common], help="this identity")
    about.add_argument("-v", "--verbose", action="store_true", help="also its key fingerprint")
    rename = commands.add_parser("rename", parents=[common], help="change the display name (the id stays)")
    rename.add_argument("name")
    delete = commands.add_parser("delete", parents=[common], help="delete an identity")
    delete.add_argument("id")
    delete.add_argument("--yes", action="store_true", help="do not ask")
    branch = commands.add_parser("branch", parents=[common], help="a branch of a conversation from one of its messages")
    branch.add_argument("message", type=int, nargs="?", help="the number of the message (without one: the messages with theirs)")
    branch.add_argument("text", nargs="?", help="what is said first in the branch")
    branch.add_argument("--chat", default="main", help="the conversation (default: the main one)")
    branch.add_argument("--no-wait", action="store_true", help="send it and return at once")
    commands.add_parser("requests", parents=[common], help="what waits for your consent, and what is allowed without")
    commands.add_parser("pause", parents=[common], help="stop its world; what is sent to it waits until it goes on")
    commands.add_parser("resume", parents=[common], help="let it go on")
    commands.add_parser("tree", parents=[common], help="its behavior tree")
    commands.add_parser("blackboard", parents=[common], help="the items its behavior tree judges by")
    memory = commands.add_parser("memory", parents=[common], help="the records of its memory, the latest first")
    memory.add_argument("-q", "--query", help="those that hold this text")
    memory.add_argument("--before", type=int, help="those with a lower number")
    memory.add_argument("--limit", type=int, default=20)
    _take_parsers(commands, common)
    chat = argparse.ArgumentParser(prog=prog, parents=[top])
    return parser, chat


def main(arguments=None, *, prog: str = "the-harness ghost"):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # a console whose code page lacks ✓: what was done is done, and is no failure
    words = list(sys.argv[1:] if arguments is None else arguments)
    parser, chat = _parser(prog=prog)
    at = _first_positional(words)
    if at is not None and words[at] not in COMMANDS:
        # the-harness ghost "TEXT": the form before say.
        print(f'{prog} "TEXT" is now {prog} say "TEXT"; the earlier form goes away in the next '
              "release", file=sys.stderr)
        words.insert(at, "say")
    try:
        if at is not None or any(word in ("-h", "--help") for word in words):
            args = parser.parse_args(words)
        else:
            args = chat.parse_args(words)
            args.command = None
        return _run(args)
    except IdentityError as error:
        print(f"{prog}: {error}", file=sys.stderr)
        return 2
    except SpendingLimit as error:
        print(f"{prog}: {error}", file=sys.stderr)
        return 3


def agent_main(arguments=None):
    """Equivalent `the-harness agent` entry point (identical to `the-harness ghost`)."""
    return main(arguments, prog="the-harness agent")


def _first_positional(words):
    """The index of the first word that is no option or option value, or None."""
    takes = {"--identity"}
    skip = False
    for index, word in enumerate(words):
        if skip:
            skip = False
            continue
        if word in takes:
            skip = True
            continue
        if not word.startswith("-"):
            return index
    return None


def _print(args, value, text):
    print(json.dumps(value, ensure_ascii=False, indent=2) if args.json else text)


def _run(args):
    command = args.command
    if command == "new":
        return _new(args)
    if command == "use":
        state.use(args.id)
        identity = Identity(args.id, create=False)
        _print(args, identity.to_dict(), f"current identity: {identity.id} ({identity.name})")
        return 0
    if command == "list":
        chosen = state.current()
        rows = [{**Identity(name, create=False).to_dict(verbose=args.verbose), "current": name == chosen}
                for name in state.identities()]
        lines = []
        for row in rows:
            mark = "*" if row["current"] else " "
            lines.append(f"{mark} {row['id']:<20} {row['name']}" + (f"  {word('life', 'paused')}" if row.get("paused") else "") + (f"  {row['fingerprint']}" if args.verbose else ""))
        _print(args, rows, "\n".join(lines) or "no identities yet")
        return 0
    if command == "delete":
        return _delete(args)
    if command in TAKE:
        return _take(args)
    if command in ("say", "chats", "branch", "requests", "stop", "pause", "resume", "tree", "blackboard", "memory", "workspaces"):
        return _over_the_host(args)
    identity = open_identity(args.identity)
    if command == "about":
        row = {**identity.to_dict(verbose=args.verbose), "current": identity.id == state.current()}
        _print(args, row, "\n".join(f"{key}: {value}" for key, value in row.items()))
        return 0
    if command == "rename":
        Ghost(identity.id).rename(args.name)
        _print(args, identity.to_dict(), f"{identity.id} is now called {identity.name}")
        return 0
    return _dialogue(args, identity)


def _new_parser(new) -> None:
    """The options of `new`: the id, a character card, and each of the fields that every frontend has for a new agent (`harness_agent.identity.creation`)."""
    from harness_agent.identity.creation import FIELDS
    from harness_agent.identity.presets import PERSONA

    helps = {"name": "its name, in any language (default: the id)", "avatar": "a color: a preset or #rrggbb; or a picture: the path of a .png", "model": "an entry of the model list (default: the one in use)",
             "text": "who it is: the first record of its memory", "workspace": "a folder it works in, or HOST:FOLDER", "limit": "what its model may use in 24 hours, in dollars",
             "work_directory": "where its world is: a folder that is empty or not there yet; it never changes (default: world in its own folder)"}
    new.add_argument("id", nargs="?", help="its id: letters, digits, _ and -; it never changes (default: from the name)")
    for field in FIELDS:
        if field["id"] != "id":
            new.add_argument("--" + field["id"].replace("_", "-"), help=helps[field["id"]], **({"type": float} if field["kind"] == "money" else {}))
    for one in PERSONA:
        options = [option["id"] for option in one.get("options", ())]
        new.add_argument("--" + one["id"].replace("_", "-"), help=one["label"]["en"].lower() + (f", up to {one['most']}: {', '.join(options)}" if one["kind"] == "some" else ""),
                         **({"choices": options} if one["kind"] == "one" else {"nargs": "+", "metavar": "TRAIT"} if one["kind"] == "some" else {}))
    new.add_argument("--card", type=Path, help="a character card (.png or .json): name, text, avatar")


def _new(args) -> int:
    from harness_agent.frontends import make
    from harness_agent.identity import cards
    from harness_agent.identity.creation import FIELDS
    from harness_agent.identity.presets import PERSONA, normalize_avatar_preset

    given = {field["id"]: value for field in FIELDS if (value := getattr(args, field["id"])) is not None} | {"action": "new", "lang": "en"}
    if persona := {one["id"]: value for one in PERSONA if (value := getattr(args, one["id"])) is not None}:
        given["persona"] = persona
    if "work_directory" in given:
        given["work_directory"] = str(Path(given["work_directory"]).expanduser().absolute())
    if "workspace" in given:
        from harness.sdk import workspaces

        given["workspace"] = workspaces.place_of(given["workspace"])
    picture = None
    if avatar := given.pop("avatar", None):
        if normalize_avatar_preset(avatar):
            given["avatar_preset"] = avatar
        elif not Path(avatar).expanduser().is_file():
            raise IdentityError(f"avatar preset/color or PNG file not found: {avatar}")
        else:
            picture = Path(avatar).expanduser()
    if args.card:
        card = cards.read(args.card)
        given = {"name": card["name"], "text": cards.soul(card)} | given
        picture = picture or (None if card["avatar"] is None or "avatar_preset" in given else Path(card["avatar"]))
    if picture is not None:
        given["avatar_png_b64"] = base64.b64encode(picture.read_bytes()).decode()
    made = make("identity", given)
    if "problem" in made:
        print(f"the workspace was not connected: {made['problem']['error']}", file=sys.stderr)
    _print(args, Identity(made["identity"], create=False).to_dict(), f"new identity {made['identity']} ({made['name']}): {made['folder']}"
           + ("" if state.current() else f"\nthe-harness agent use {made['identity']} makes it the current one"))
    return 0


def _over_the_host(args):
    """What the terminal chat and the app do too, over the session host."""
    from harness.sdk import workspaces
    from harness_agent.frontends import Client, memory_lines, message_lines, request_lines

    client = Client(open_identity(args.identity).id)
    about = workspaces.find(client.workspaces(), args.workspace)["workspace"] if getattr(args, "workspace", None) else None
    if args.command == "workspaces":
        _workspaces(args, client, about)
    elif args.command == "say":
        _said(args, client, client.say(args.text, args.chat, wait=not args.no_wait, about=about))
    elif args.command == "branch":
        if args.message is not None and not (args.text or "").strip():
            raise Problem("nothing was given to say in the branch", 'the-harness ghost branch NUMBER "TEXT"', code="no_text")
        found = client.get("chat", chat=args.chat, limit=1 if args.text else 40, before=args.message and args.message + 1)["records"]
        if args.message is None:
            _print(args, found, "\n".join(message_lines(found, client.people()[0])))
        elif not found or found[0]["seq"] != args.message:
            raise Problem(f"no message {args.message} in this conversation", "the-harness ghost branch lists them", code="no_message")
        else:
            _said(args, client, client.say(args.text, f"branch:{found[0]['id']}", wait=not args.no_wait))
    elif args.command == "requests":
        found = client.get("consent")
        _print(args, found, "\n".join(request_lines(found)))
    elif args.command in ("pause", "resume"):
        status = client.pause() if args.command == "pause" else client.resume()
        _print(args, status, f"{client.identity} · {agent_text.life_text(status['state'], status.get('problem')) or word('workspace', 'running')}")
    elif args.command == "stop":
        answer = client.stop(args.chat, about)
        _print(args, answer, "stopped" if answer["stopped"] else "nothing was running")
    elif args.command == "tree":
        found = client.get("behavior_tree")
        _print(args, found["nodes"], "\n".join(agent_text.tree_rows(found)))
    elif args.command == "blackboard":
        found = client.blackboard()
        _print(args, found, "\n".join(agent_text.blackboard_rows(found)) or "(empty)")
    elif args.command == "memory":
        found = client.memory(args.query, before=args.before, limit=args.limit)
        _print(args, found, "\n".join(memory_lines(found)))
    else:
        rows, lines = client.chats(args.query), []
        for row, title in agent_text.conversations(rows) if not args.query else [(row, str(row["title"])) for row in rows]:
            marks = [mark for mark, on in (("working", row["busy"]), (f"{row['unread']} new", row["unread"])) if on]
            lines.append(f"  {row['chat']:<20} {title[:44]:<44} {' · '.join(marks)}".rstrip())
            if row.get("match") and row["match"] != row["title"]:
                lines.append(f"  {'':<20} {row['match'][:100]}")
        _print(args, rows, "\n".join(lines) or "no chats match")
    return 0


def _said(args, client, answer):
    """What came of a message."""
    if args.json:
        print(json.dumps(answer, ensure_ascii=False))
    elif args.no_wait:
        print(f"waits until {client.identity} goes on" if answer.get("queued") else f"sent to {client.identity}")
    else:
        print(f"[{client.identity}]", file=sys.stderr)
        if answer.get("interrupted"):
            print(f"(stopped: {answer['interrupted']})", file=sys.stderr)
        print(answer.get("answer") or "")


def _workspaces(args, client, path):
    from harness.sdk import workspaces
    from harness_agent.frontends import window_lines, workspace_lines

    if args.action == "connect":
        row = client.connect_workspace(workspaces.place_of(args.place), args.title)
        _print(args, row, f"connected {row['title']}: {workspaces.where(row)}" if row else f"connects when {client.identity} goes on")
    elif args.action == "disconnect":
        row = client.disconnect_workspace(path)
        _print(args, row, f"disconnected {row['title']}" if row else f"disconnects when {client.identity} goes on")
    elif args.action == "show":
        row, chat = client.workspace(path, limit=50), client.chat(about=path, limit=50)
        _print(args, {"workspace": row, "messages": chat["records"]},
               "\n".join([f"{row['title']} · {workspaces.state_of(row)} · {workspaces.where(row)}", *(window_lines(chat["records"], row["commands"]) or ["  empty"])]))
    else:
        rows = client.workspaces()
        _print(args, rows, "\n".join(workspace_lines(rows)) or "none")


def _delete(args):
    identity = Identity(args.id, create=False)
    spent = identity.account().day()
    print(f"Delete identity {identity.id} ({identity.name}): its world with its conversations and its memory, its key pair and its "
          f"spending record (today {spending.usd(spent['cost_usd'])}, {spent['calls']} calls). "
          "Its channels: none bound. This cannot be undone.", file=sys.stderr)
    if not args.yes:
        if not interactive():
            print("the-harness agent: give --yes to delete without a terminal to ask", file=sys.stderr)
            return 2
        print(f"Type the id ({identity.id}) to delete it: ", end="", file=sys.stderr, flush=True)
        try:
            if input().strip() != identity.id:
                print("not deleted", file=sys.stderr)
                return 1
        except EOFError:
            return 1
    state.delete(identity.id)
    _print(args, {"deleted": identity.id}, f"deleted {identity.id}")
    return 0


def _dialogue(args, identity):
    """Say what is typed, message for message, over the session host."""
    from harness_agent.frontends import Client

    client = Client(identity.id)
    print(f"{identity.name} ({identity.id}). /exit ends this.")
    try:
        while (text := input("You: ").strip()) != "/exit":
            if text:
                try:
                    print(client.say(text, wait=True).get("answer") or "")
                except Problem as error:
                    print(problems.said(error), file=sys.stderr)
    except EOFError:
        pass
    except KeyboardInterrupt:
        client.stop()
        return 130
    return 0


def _take_parsers(commands, common):
    """harness agent share, adopt, backup, restore, retire and import (take.py)."""
    share = commands.add_parser("share", parents=[common], help="share it as a package: name, avatar and who it is",
                                epilog="the-harness agent share default --to github:you/yu-agent; the-harness agent share "
                                       "default --to ./shared; the-harness agent share default --card --to yu.png")
    share.add_argument("id", help="the identity to share")
    share.add_argument("--to", required=True, help="github:OWNER/REPO[#FOLDER], git:URL[#FOLDER], USER@HOST:FOLDER, "
                       "a folder or .tar.gz file here; with --card a .png or .json file")
    share.add_argument("--public", action="store_true", help="a GitHub repository it creates is public "
                       "(default: private)")
    share.add_argument("--card", action="store_true", help="a Character Card V3 with its name, avatar and who it is")
    share.add_argument("--name", help="the package's name (default: the id)")
    share.add_argument("--version", dest="package_version", metavar="VERSION", help="the package's version")
    share.add_argument("--url", help="the web address of the folder an archive goes to")
    share.add_argument("--yes", "-y", action="store_true", help="publish without asking (after printing what goes)")
    adopt = commands.add_parser("adopt", parents=[common], help="a new identity from a shared one or a character card")
    adopt.add_argument("source", help="its link (github:OWNER/REPO, a git or archive URL), folder, "
                       "archive, or character card (.png, .json)")
    adopt.add_argument("--id", dest="new_id", help="the new identity's id (default: from its name)")
    backup = commands.add_parser("backup", parents=[common], help="a full backup encrypted with a passphrase")
    backup.add_argument("id", help="the identity to back up")
    backup.add_argument("-o", "--output", type=Path, help="the file (default: ID.harness-backup)")
    backup.add_argument("--with-keys", action="store_true", help="also the model keys (they are global)")
    restore = commands.add_parser("restore", parents=[common], help="restore a backup on this computer")
    restore.add_argument("file", type=Path)
    restore.add_argument("--replace", action="store_true", help="restore over an identity of that id here (the one "
                         "here is kept aside)")
    retire = commands.add_parser("retire", parents=[common], help="stop it on this computer after it moved")
    retire.add_argument("id")
    retire.add_argument("--yes", action="store_true", help="do not ask")
    unretire = commands.add_parser("unretire", parents=[common], help="re-enable a retired identity on this computer")
    unretire.add_argument("id")
    bring = commands.add_parser("import", parents=[common], help="bring an OpenClaw or Hermes agent over: its name and who it is")
    bring.add_argument("kind", choices=("openclaw", "hermes"))
    bring.add_argument("folder", nargs="?", type=Path, help="its workspace or profile (default: where it keeps it)")
    bring.add_argument("--id", dest="new_id", help="the new identity's id")


def _passphrase(prompt, *, twice=False):
    import getpass
    import os

    given = os.environ.get("HARNESS_BACKUP_PASSPHRASE")
    if given:
        return given
    if not interactive():
        raise ValueError("a passphrase is asked in a terminal; a script sets HARNESS_BACKUP_PASSPHRASE")
    first = getpass.getpass(prompt)
    if twice and getpass.getpass("again: ") != first:
        raise ValueError("the two passphrases differ")
    return first


def _show_preview(preview, *, destination, private=None):
    """Everything that becomes public, before the owner says yes."""
    print(f"  to {destination}" + (f" ({preview['creates']} repository, created)" if preview.get("creates") else "")
          + ("" if private is None else f" · {'private' if private else 'public'} if created"), file=sys.stderr)
    print("  public:", file=sys.stderr)
    for row in preview["texts"]:
        print(f"  ── {row['file']}", file=sys.stderr)
        for line in row["text"].rstrip("\n").splitlines() or [""]:
            print(f"     {line}", file=sys.stderr)
    for name in preview.get("other_files") or ():
        print(f"  ── {name}", file=sys.stderr)
    print(f"  not included: {' · '.join(preview['left_out'])}", file=sys.stderr)


def _take(args):
    from harness_agent.identity import take

    try:
        return _take_run(args, take)
    except ValueError as error:
        print(f"the-harness agent {args.command}: {error}", file=sys.stderr)
        return 2


def _take_run(args, take):
    command = args.command

    def confirm(preview):
        _show_preview(preview, destination=args.to, private=None if args.card else not args.public)
        if args.yes:
            return True
        if not interactive():
            print("the-harness agent share --yes publishes it", file=sys.stderr)
            return False
        return input("Publish? [y/N] ").strip().lower() in ("y", "yes")

    if command == "share":
        identity = Identity(state.resolve(args.id), create=False)
        if args.card:
            result = take.share_card(identity, args.to, confirm=confirm)
        else:
            result = take.share(identity, args.to, name=args.name, version=args.package_version,
                                public=args.public, url=args.url or "", confirm=confirm,
                                log=lambda text: print(text, file=sys.stderr))
        if result.get("needs_consent"):
            return 1
        _print(args, result, f"✓ {result['sent']}" + (f"\nOthers adopt it with:\n  {result['install']}"
                                                       if result.get("install") else ""))
        return 0
    if command == "adopt":
        from harness_agent.frontends import make

        here = Path(args.source).expanduser()
        result = make("take", {"action": "adopt", "source": str(here.absolute()) if here.exists() else args.source, "id": args.new_id})
        _print(args, result, f"✓ new identity {result['identity']} ({result['name']}) · new key")
        return 0
    if command == "backup":
        identity = Identity(state.resolve(args.id), create=False)
        output = args.output or Path(f"{identity.id}.harness-backup")
        print("The backup holds the private key, the world and this identity's channel credentials"
              + (" and the model keys" if args.with_keys else "") + "; keep it private.", file=sys.stderr)
        result = take.backup(identity, output, _passphrase("passphrase: ", twice=True), with_keys=args.with_keys)
        _print(args, result, f"✓ {output} · encrypted · model keys "
               + ("included" if args.with_keys else "not included (--with-keys)"))
        return 0
    if command == "restore":
        result = take.restore(args.file, _passphrase("passphrase: "), replace=args.replace)
        _print(args, result, f"✓ {result['identity']} {result['name']}"
               + (f" · log in to channels again: {', '.join(result['channels'])}" if result["channels"] else "")
               + (f" · model keys: {', '.join(result['model_keys'])}" if result["model_keys"] else ""))
        return 0
    if command == "retire":
        identity = Identity(args.id, create=False)
        state.check_here(identity.directory)
        if not args.yes and interactive():
            print(f"Retire {identity.id} ({identity.name}) on this computer? It stops here, and opening it here "
                  "says it has moved. [y/N] ", end="", file=sys.stderr, flush=True)
            if input().strip().lower() not in ("y", "yes"):
                return 1
        result = take.retire(identity)
        _print(args, result, "✓ stopped · opening it here says it has moved")
        return 0
    if command == "unretire":
        identity = Identity(state.resolve(args.id, allow_retired=True), create=False)
        result = take.unretire(identity)
        label = (f"✓ {identity.id} ({identity.name}) re-enabled on this computer"
                 if result["was_retired"]
                 else f"✓ {identity.id} ({identity.name}) is already active")
        _print(args, result, label)
        return 0
    from harness_agent.frontends import make

    result = make("take", {"action": "import", "kind": args.kind, "folder": str(Path(args.folder).expanduser().absolute()) if args.folder else None, "id": args.new_id})
    _print(args, result, f"✓ new identity {result['identity']} ({result['name']}) from {args.kind}: "
           f"no memory, skills, channel tokens or keys\n  {result['suggest']}")
    return 0


def _dollars(text: str) -> float | None:
    try:
        return spending.quota_limit(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def usage(arguments=None):
    """harness usage: what an identity's model calls cost today and this week, and its quota."""
    parser = argparse.ArgumentParser(prog="the-harness usage", description="What an agent identity spent on model calls "
                                     "today, by conversation and task, and the quota of its model")
    parser.add_argument("--identity", help="the identity (default: the current one, the-harness agent use)")
    parser.add_argument("--range", choices=["today", "week", "month"], help="the stretch: today (default), week "
                        "(the last 7 days) or month (the last 30)")
    parser.add_argument("--from", dest="start", metavar="DAY", help="from this day (YYYY-MM-DD) instead of a range")
    parser.add_argument("--to", dest="end", metavar="DAY", help="to this day (default: today)")
    parser.add_argument("--week", action="store_true", help="the same as --range week")
    parser.add_argument("--limit", type=_dollars, default=argparse.SUPPRESS, metavar="DOLLARS",
                        help="what its model may use in 24 hours, in dollars at list prices, or none")
    parser.add_argument("--fill", action="store_true", help="fill its quota up")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(arguments)
    from harness_agent.frontends import Client, usage_lines

    try:
        identity = open_identity(args.identity)
        client = Client(identity.id)
        if args.fill or hasattr(args, "limit"):
            client.quota(**({"limit": args.limit} if hasattr(args, "limit") else {}), **({"fill": True} if args.fill else {}))
        answer = client.usage(args.week, args.range or ("week" if args.week else "today"), args.start, args.end)
    except (IdentityError, Problem, ValueError) as error:
        print(f"the-harness usage: {error}", file=sys.stderr)
        return 2
    _print(args, answer, "\n".join([f"{identity.id} ({identity.name})", *usage_lines(answer)]))
    return 0
