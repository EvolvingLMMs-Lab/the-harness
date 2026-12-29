"""The terminal chat in the language of the settings: every sentence of it is there in Chinese and in English, the code
takes each from the tables (harness/texts.py, harness/words.py), and both fit a terminal of 80 columns."""
import ast
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import helpers
from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.data_structures import Size
from prompt_toolkit.document import Document

from harness import words
from harness.core.format import cells
from harness.runtime.safety import approval
from harness.settings import Settings
from harness.texts import TEXTS
from harness.tui import agent as life_view
from harness.tui.chat import LOST, Completions, Offered
from harness.words import WORDS
from test_tui_recovery import chat as bare_chat

TUI = helpers.ROOT / "src/harness/tui"
CODE = [path for folder in ("src/harness", "packages") for path in (helpers.ROOT / folder).rglob("*.py")]
HOLE = re.compile(r"{(\w+)}")
CHINESE = re.compile(r"[一-鿿]")

# What stays as it is in a Chinese sentence: names, keys, what is typed.
KEPT = set("""ACP AGENTS.md API Agent Alacritty App Apple Backspace Bot CLAUDE.md Cmd Code Ctrl Cursor EDITOR End Enter Esc Escape GNOME Ghost Ghostty Harness Home ID JSON Key
    Keyboard Kitty MCP Meta Node.js Open Option PgDn PgUp Preferences Python Registry Shift Shortcuts Tab Terminal The VS VSCode VTE Warp WezTerm Windows Windsurf Zed
    alt always ask auto app bindings cmd ctrl esc https iTerm id json macOS nodejs.org null on plan readline session.agents session.environment shell shift tmux tmux.conf tokens vi wechat wq
    DOLLARS HH LEVEL MM NAME REQUEST default fill harness limit month value week agent backup doctor eval file full host identity install stop the-harness update""".split())

# English in the code of the terminal chat that is not said to the person in it, or is a name.
NAMES = {"The Harness", "API Key", "MCP Registry", "Windows Terminal", "Windows Console", "Apple Terminal", "Application Support",
         "permissions and limits", "its own default", "more agents", "kept no conversation"}  # what is read, or stands for something
STYLE = re.compile(r"(bg:|fg:|class:|bold|dim|italic|reverse|#)[\w:# .-]*")
ELSEWHERE = {"__init__.py", "clipboard.py", "pty.py"}  # before there is a chat, a program of the system, the command line


def named(node):
    """The names that an argument can be: its own, either of two, those that a pattern with holes fits; None is any."""
    if isinstance(node, ast.Constant):
        return [node.value]
    if isinstance(node, ast.IfExp):
        return named(node.body) + named(node.orelse)
    if isinstance(node, ast.JoinedStr):
        return [re.compile("".join(re.escape(part.value) if isinstance(part, ast.Constant) else ".+" for part in node.values))]
    return [None]


def called(node):
    return getattr(node.func, "id", getattr(node.func, "attr", "")) if isinstance(node, ast.Call) else ""


class SentencesTests(unittest.TestCase):
    maxDiff = None

    def test_every_sentence_is_there_in_both_languages_with_the_same_places_to_fill(self):
        for table in (TEXTS, WORDS, {"approval": approval.WORDS}):
            for group, found in table.items():
                for name, said in found.items():
                    with self.subTest(group=group, name=name):
                        chinese, english = said
                        self.assertTrue(chinese.strip() and english.strip())
                        self.assertEqual(set(HOLE.findall(chinese)), set(HOLE.findall(english)))
                        self.assertFalse(CHINESE.search(english))

    def test_a_chinese_sentence_has_no_english_but_names_keys_and_what_is_typed(self):
        for table in (TEXTS, WORDS, {"approval": approval.WORDS}):
            for group, found in table.items():
                for name, (chinese, _) in found.items():
                    left = re.sub(r"{\w+}|https://\S+|/[a-z][\w-]*", " ", chinese)
                    self.assertEqual([one for one in re.findall(r"[A-Za-z][A-Za-z.-]+", left) if one.strip(".-") not in KEPT], [], f"{group}/{name}: {chinese}")

    def test_the_code_names_sentences_that_there_are_and_every_one_is_used(self):
        used, wrong = {group: set() for group in TEXTS}, []
        for path in CODE:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                name, where = called(node), f"{path.name}:{getattr(node, 'lineno', 0)}"
                if name == "hint_of":
                    given = [*node.args[:1], *(one.value for one in node.keywords if one.arg == "back")]
                    used["act"] |= {one for argument in given for one in named(argument) if one}
                table = {"t": TEXTS, "word": WORDS}.get(name) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) else None
                if table is None or len(node.args) < 2:
                    continue
                for group in filter(None, named(node.args[0])):
                    for one in named(node.args[1]):
                        there = table.get(group, {})
                        hit = set(there) if one is None else {key for key in there if one.fullmatch(key)} if isinstance(one, re.Pattern) else {one} & set(there)
                        if not hit:
                            wrong.append(f"{where} {group}/{one}")
                        if name == "t":
                            used[group] |= hit
                            given = {one.arg for one in node.keywords}
                            if isinstance(one, str) and hit and None not in given and given != set(HOLE.findall(there[one][1])):
                                wrong.append(f"{where} {group}/{one}: {given}")
        self.assertEqual(wrong, [])
        self.assertEqual([f"{group}/{one}" for group, found in TEXTS.items() for one in set(found) - used[group]], [])

    def test_the_code_of_the_terminal_chat_has_no_sentence_of_its_own(self):
        keys = {name for table in (TEXTS, WORDS) for group, found in table.items() for name in (group, *found)}
        left = []
        for path in TUI.glob("*.py"):
            tree, skipped = ast.parse(path.read_text(encoding="utf-8")), set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) or called(node) in ("t", "word"):
                    skipped |= {id(one) for one in ast.walk(node)}
            for node in ast.walk(tree) if path.name not in ELSEWHERE else ():
                said = node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skipped else ""
                plain = said
                for name in NAMES:
                    plain = plain.replace(name, "")
                if CHINESE.search(said) or re.search(r"[A-Za-z]{2,}[,.:;]? [A-Za-z]{2,}", plain) and said not in keys and not said.strip().startswith(("/", "set -")) and not STYLE.fullmatch(said):
                    left.append(f"{path.name}:{node.lineno} {said[:80]}")
        self.assertEqual(left, [])


class LanguageTests(unittest.TestCase):
    def setUp(self):
        before = words.spoken()
        self.addCleanup(words.speak, before)

    def test_it_is_that_of_the_settings_and_else_that_of_the_system(self):
        for chosen, environment, system, said in (("zh", "en_US.UTF-8", None, "zh"), ("en", "zh_CN.UTF-8", None, "en"), ("system", "zh_CN.UTF-8", None, "zh"),
                                                  ("system", "", "Chinese (Simplified)_China", "zh"), ("system", "", "English_United States", "en"), ("fr", "zh_CN.UTF-8", None, "en")):
            with self.subTest(chosen=chosen, environment=environment, system=system), mock.patch.dict("os.environ", {"LANG": environment, "LC_ALL": ""}), \
                    mock.patch("locale.getlocale", return_value=(system, None)):
                self.assertEqual(words.lang_of({"general": {"language": chosen}}), said)

    def test_the_chat_speaks_what_is_set_and_changes_with_it(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch("harness.tui.chat.data", return_value=Path(folder)):
            chat = bare_chat(level="ask_each", exec_mode="ask", vim=False)
            for language, said in (("zh", "未连接"), ("en", "not connected")):
                Settings(folder).update({"general": {"language": language}})
                chat._read_settings()
                self.assertEqual(chat.language(), language)
                self.assertIn(said, _line(chat, status=LOST))


def _line(chat, **fields):
    """What is under the input: the hint on the left and the state on the right."""
    chat.__dict__.update({"identity": {"id": "mika", "name": "Mika"}, "requests": [], "elsewhere": 0, "waiting": None, "search": None, "stash": None, "vim": False,
                          "model_options": None} | fields)
    return "".join(text for _, text in [*chat._hint(), *chat._status()])


class WidthTests(unittest.TestCase):
    """In a terminal of 80 columns, in both languages: nothing takes a second line and the state on the right is there."""

    def chat(self, **fields):
        found = bare_chat(model="claude/opus", **fields)
        found.app.output = SimpleNamespace(get_size=lambda: Size(rows=24, columns=80))
        return found

    def test_the_line_under_the_input_has_its_state(self):
        for language in ("zh", "en"):
            conversation = life_view.AgentChat(mock.Mock(), {"id": "mika", "name": "Mika"})
            for fields in ({"status": LOST}, {"requests": [{}]}, {"stash": "x"}, {"vim": False, "armed": {"leave": ("ctrl+c", 1e12)}}):
                with self.subTest(language=language, fields=fields), helpers.speaking(language):
                    line = _line(self.chat(conversation=conversation), **fields)
                    self.assertLessEqual(cells(line), 80)
                    self.assertIn("opus", line)

    def test_the_keys_have_their_columns(self):
        for language in ("zh", "en"):
            with self.subTest(language), helpers.speaking(language):
                rows = self.chat(conversation=None).shortcut_rows(77)
                self.assertLessEqual(max(map(cells, rows)), 77)

    def test_the_list_of_the_commands_says_what_they_do(self):
        for language in ("zh", "en"):
            with helpers.speaking(language):
                chat = self.chat(conversation=None)
                offered = list(Completions(chat).get_completions(Document("/"), CompleteEvent()))
                app = SimpleNamespace(current_buffer=SimpleNamespace(complete_state=SimpleNamespace(completions=offered, complete_index=0)))
                with mock.patch("prompt_toolkit.layout.menus.get_app", return_value=app):
                    shown = Offered().create_content(80, 8)
                for number, one in enumerate(offered):
                    line = "".join(text for _, text in shown.get_line(number))
                    self.assertLessEqual(cells(line), 80)
                    self.assertIn(one.display_meta_text[:12], line)

    def test_a_command_and_what_it_does_are_on_one_line(self):
        for language in ("zh", "en"):
            with helpers.speaking(language):
                for name, found in self.chat(conversation=None).offered().items():
                    self.assertLessEqual(cells(found.note), 80, f"{language} /{name}: {found.note}")


if __name__ == "__main__":
    unittest.main()
