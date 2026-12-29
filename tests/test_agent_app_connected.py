"""What participants connected (harness_agent.app.connected): each connection is an object of the App, which decides itself whose messages come in, contains what came of what is there, and
has what can be done there as its programs. The platform is a stand-in that is only a declaration and the events of it."""

from __future__ import annotations

import json
import unittest

from test_agent_app_consent import ConsentCase  # first: it finds the packages

from harness_agent.app import COMPONENTS, NOT_SENT, SENT, exchanged, upgrade
from harness_agent.app.admission import ADDRESSED, ARRIVED, ASK_FIRST, EVERYONE, LISTED, WORDS
from harness_agent.app.connected import (ACT, CONNECT, CONNECTED, CONNECTING, DECLARED, DISCONNECT, DISCONNECTED, DONE, JOINED, KEPT, NEWS, NOT_CONNECTED, NOT_JOINED, SETTINGS, STATE)
from harness_agent.app.consent import ADMISSION, ADMIT, ALLOW, ALLOW_ONCE, CONSENTING, REFUSE, REQUEST, WITHDRAW
from harness_agent.app.conversations import CHANGED, MESSAGE
from harness_agent.app.installing import ADOPTED, INSTALL, REMOVE
from harness_agent.world import EXTERNAL_EVENT, NoSuchObject, Refused, WorldError
from said import said, words
from test_world_objects import everything, execute

TEXT = {"text": {"required": True, "about": "text", "schema": {"type": "string"}}}
DECLARATION = {
    "things": {"house": {"in": None}, "hall": {"in": "house"}, "chat": {"in": None}, "page": {"in": "house"}},
    "programs": {
        "": {"list_halls": {"verb": "there.list_halls", "effect": "read", "about": "The halls there are.", "takes": {}},
             "write_to": {"verb": "there.write_to", "effect": "send", "about": "Write.", "takes": TEXT | {"account": {"required": True, "about": "who"}}, "to": "account"}},
        "house": {"open_page": {"verb": "there.open_page", "effect": "read", "about": "Get a page.", "takes": {"page": {"required": True, "about": "which"}}, "gives": "page"}},
        "hall": {"read": {"verb": "there.read", "effect": "read", "about": "What was said, from there.", "takes": {}}, "rename": {"verb": "there.rename", "effect": "change", "about": "", "takes": TEXT}},
        "message": {"react": {"verb": "there.react", "effect": "change", "about": "", "takes": {"emoji": {"required": True, "about": "one"}}}}},
    "messages": {"send": True, "reply": True, "private": "private:", "kind": "chat"}}
S = "/App/there"
LIN, KAI = ({"platform": "there", "account": account} for account in ("lin", "kai"))
CHAT = f"{S}/private:lin"
HALL = [{"kind": "house", "id": "h1", "name": "Tea house"}, {"kind": "hall", "id": "hall:7", "name": "#green"}]
IN_HALL = f"{S}/house:h1/hall:7"


class ConnectedCase(ConsentCase):
    NAME, DECLARATION = "there", DECLARATION
    WAYS = {"people": ASK_FIRST, "groups": ASK_FIRST}

    def begin(self):
        super().begin()
        self.install()
        self.sent.clear()

    def install(self, name=None, **more):
        name = name or self.NAME
        told = self.happens("App", INSTALL, participant=self.OWNER, content={"what": name, "name": name, "title": name.title(), "declared": self.DECLARATION, "admission": self.WAYS} | more)
        self.happens(name, STATE, content={"state": CONNECTED, "account": "me"})
        return told

    def happens(self, component, kind, **fields):
        """An external event. Gives what others are told of it."""
        occurred = self.w.event_occurred(EXTERNAL_EVENT, exchanged(component, kind, **fields))
        self.assertTrue(occurred.entered, occurred.reason)
        return next(iter(self.w.executions(occurred.executions[0] - 1))).result

    def says(self, who, text, message=None, layers=None, **more):
        """Somebody says something there: in private, or in a hall if one is named."""
        account = who["account"]
        where = {"in": layers, "group": layers[-1]["id"]} if layers else {"in": [{"kind": "chat", "id": f"private:{account}", "name": account.title()}], "person": who, "title": account.title()}
        content = {"text": text, "entry": {"data": {"message": message}}} if isinstance(text, str) else text
        return self.happens("there", MESSAGE, participant=who, id=message, content=where | {"message": content} | more)

    def admit(self, *people, groups=()):
        return self.consent(ADMIT, S, self.OWNER, people=list(people), groups=list(groups))

    def request(self, path, **given):
        """The Agent asks for something that it may not do itself."""
        return execute(self.w, self.w.resolve("/Agent"), "call", {"path": path, "program": REQUEST, "with": given})

    def there(self, path):
        try:
            return [words(self.content(f"{path}/{name}")["content"]) for name in self.names(path) if name.isdecimal()]
        except NoSuchObject:
            return None

    def out(self):
        """What was sent out since this was asked last."""
        found, self.sent[:] = list(self.sent), []
        return found

    def fails(self, *asked, saying="", **given):
        still = self.disk()
        with self.assertRaisesRegex(WorldError, saying):
            self.call(*asked, **given)
        self.assertEqual(self.disk(), still)


class WhereItIsTests(ConnectedCase):
    def test_the_app_contains_eight_objects_and_one_more_for_each_connection(self):
        first = [component.name for component in COMPONENTS]
        self.assertEqual((len(first), self.names("/App")), (8, [*first, "there"]))
        self.install("there-2")  # another account on the same platform
        self.assertEqual(self.names("/App"), [*first, "there", "there-2"])
        self.assertEqual(self.content("/App")["receive"]["there-2"], "receive")
        self.assertEqual({name for name in self.names("/App") if "component" in self.content(f"/App/{name}")}, set())  # no object says what sort of object it is

    def test_only_what_came_is_an_object(self):
        self.admit(LIN, groups=["hall:7"])
        self.assertEqual(self.names(S), [])
        self.says(LIN, "hi", "m1", HALL)
        self.assertEqual((self.names(S), self.names(f"{S}/house:h1"), self.names(IN_HALL)), (["house:h1"], ["hall:7"], ["1"]))

    def test_a_message_is_in_what_gives_what_was_said_before(self):
        self.admit(LIN, KAI, groups=["hall:7"])
        for number in (1, 2):
            self.says(LIN, f"n{number}", f"m{number}")
        self.says(KAI, "elsewhere", "m8")
        told = self.says(LIN, "n3", "m3")
        self.assertEqual((told["kind"], told["object"], told["participant"], told["component"]), (MESSAGE, f"{CHAT}/3", LIN, "there"))
        self.says(LIN, "in the hall", "m4", HALL)
        read = self.call("/Agent", "read", CHAT)
        self.assertEqual([words(one["content"]) for one in read["messages"]], ["n1", "n2", "n3"])
        self.assertEqual((read["participant"], read["name"], read["kind"]), (LIN, "Lin", "chat"))
        self.assertEqual([words(one["content"]) for one in self.call("/Agent", "read", IN_HALL)["messages"]], ["in the hall"])
        self.assertEqual(self.call("/Agent", "read", f"{S}/house:h1")["contains"], [IN_HALL])
        self.assertEqual(self.says(LIN, "n3", "m3")["object"], f"{CHAT}/3")  # the platform repeats it
        self.assertEqual(self.there(CHAT), ["n1", "n2", "n3"])

    def test_the_code_that_all_connections_have_knows_no_platform(self):
        from harness_agent.app import admission, connected, conversations, installing

        for module in (admission, connected, conversations, installing):
            with open(module.__file__, encoding="utf-8") as file:
                source = file.read().lower()
            for word in ("slack", "discord", "telegram", "github", "feishu", "matrix", "dingtalk", "qq", "channel", "issue", "repositor", "guild", "email"):
                self.assertNotIn(word, source, module.__name__)


class WhoComesInTests(ConnectedCase):
    def test_what_somebody_says_who_is_not_let_in_is_no_message(self):
        before = self.last()
        told = self.says(LIN, "a secret", "m1")
        asked = f"{S}/request-1"
        self.assertEqual({name: told[name] for name in ("kind", "object", "component", "participant")}, {"kind": ARRIVED, "object": asked, "component": "there", "participant": LIN})
        self.assertEqual((self.names(S), self.names("/App/chat"), self.names("/App/group_chat")), (["request-1"], [], []))
        self.assertEqual([(one.path, one.program) for one in self.w.executions(before) if one.caller is None or one.caller == self.w.resolve("/App")][:2], [("/App", "receive"), (S, "receive")])
        read = self.call("/Agent", "read", asked)
        self.assertEqual({name: read[name] for name in ("participant", "title", "said", "state")}, {"participant": LIN, "title": "Lin", "said": 1, "state": "waiting"})
        self.assertNotIn("secret", json.dumps(read) + json.dumps(self.call("/Agent", "read", S)) + json.dumps(told))
        for path in (asked, f"{asked}/words-1"):
            for program in self.w.programs(self.w.resolve(path)):
                if (path, program) != (asked, "read"):
                    for by in ("/Agent", "/other"):
                        with self.assertRaises(Refused):
                            self.call(by, program, path)
        for program in ("read_request", "admit"):
            for by in ("/Agent", "/other"):
                self.denied(by, program, S, request="request-1")

        self.assertIsNone(self.says(LIN, "two", "m2"))  # and nobody is told once more
        self.assertIsNone(self.says(LIN, "two", "m2"))
        self.assertEqual(self.call("/Agent", "read", asked)["said"], 2)
        self.says(KAI, "kai", "m9")
        self.assertEqual(self.names(S), ["request-1", "request-2"])
        self.assertIsNone(self.there(CHAT))

        before = self.last()
        told = self.consent(ADMIT, S, self.OWNER, request="request-1")
        self.assertEqual((told["kind"], told["object"], self.there(CHAT)), (ADMIT, CHAT, ["a secret", "two"]))
        by = {(one.path, one.caller and self.w.path(one.caller)) for one in self.w.executions(before) for change in one.changed if change.path in (f"{CHAT}/1", CHAT) and change.how == "created"}
        self.assertEqual(by, {(S, "/App"), (S, S), (CHAT, S)} & by)
        self.assertEqual(self.says(LIN, "three", "m3")["object"], f"{CHAT}/3")
        self.assertEqual(self.names("/App/chat"), [])
        self.assertEqual(self.call("/Agent", "read", asked)["state"], "admitted")

    def test_what_a_participant_lets_the_agent_do(self):
        self.says(LIN, "a secret", "m1")
        self.consent(ALLOW, S, self.OWNER, program="read_request")
        self.assertEqual([words(one["content"]) for one in self.call("/Agent", "read_request", S, request="request-1")], ["a secret"])
        self.denied("/other", "read_request", S, request="request-1")
        self.consent(ALLOW, S, self.OWNER, program="admit")
        self.assertEqual(self.call("/Agent", "admit", S, request="request-1"), CHAT)
        self.assertEqual(self.there(CHAT), ["a secret"])

    def test_one_that_is_refused_and_one_that_is_not_let_in_any_more(self):
        self.says(LIN, "hi", "m1")
        self.assertEqual(self.consent(ADMIT, S, self.OWNER, request="request-1", admitted=False)["admitted"], False)
        self.assertIsNone(self.says(LIN, "please", "m2"))
        self.assertEqual((self.names(S), self.call("/Agent", "read", f"{S}/request-1")["state"]), (["request-1"], "refused"))
        self.admit(LIN)
        self.says(LIN, "thanks", "m3")
        self.assertEqual(self.there(CHAT), ["thanks"])
        self.consent(ADMIT, S, self.OWNER, people=[LIN], admitted=False)
        self.assertIsNone(self.says(LIN, "again", "m4"))
        self.fails("/Agent", "send", CHAT, content="hello", saying="refused")
        self.assertEqual((self.there(CHAT), self.out()), (["thanks"], []))

    def test_people_and_groups_are_decided_apart(self):
        self.consent(ADMISSION, S, self.OWNER, people=EVERYONE)
        self.says(LIN, "hi", "m1")
        self.assertEqual(self.there(CHAT), ["hi"])
        told = self.says(LIN, "in the hall", "m2", HALL)
        self.assertEqual((told["kind"], self.names(IN_HALL)), (ARRIVED, []))  # the group is there, and what was said is not
        self.assertEqual(self.call("/Agent", "read", told["object"])["from"], [LIN])
        self.consent(ADMISSION, S, self.OWNER, groups=LISTED)
        self.assertIsNone(self.says(KAI, "in another", "m3", [HALL[0], HALL[1] | {"id": "hall:8"}]))
        self.assertEqual(self.names(f"{S}/house:h1/hall:8"), [])
        self.consent(ADMIT, S, self.OWNER, request=told["object"])
        self.assertEqual(self.there(IN_HALL), ["in the hall"])

    def test_only_what_is_addressed_to_the_account(self):
        self.admit(groups=["hall:7"])
        self.consent(ADMISSION, S, self.OWNER, hears={"hall:7": ADDRESSED})
        self.assertIsNone(self.says(LIN, "to the others", "m1", HALL, addressed=False))
        self.says(LIN, "to you", "m2", HALL, addressed=True)
        self.assertEqual(self.there(IN_HALL), ["to you"])

    def test_who_is_let_in_brings_nothing_about(self):
        self.admit(LIN)
        self.says(KAI, "hi", "m1")
        still = {name: value for name, value in self.content(S).items() if name != "arrivals"}
        for kind, content in ((ADMIT, {"request": "request-1"}), (ADMISSION, {"people": EVERYONE}), (ALLOW, {"program": "admit"}), (CONSENTING, {"add": [LIN]}), (SETTINGS, {"settings": {"a": 1}})):
            self.refused(exchanged("there", kind, participant=LIN, object=S, content=content))
        for kind in (STATE, DECLARED, NEWS, KEPT, JOINED, DONE):
            self.refused(exchanged("there", kind, participant=self.OWNER, object=S, content={"state": CONNECTED, "in": [], "news": {}}))
        self.assertEqual(self.content(S), still | {"arrivals": 1})

    def test_a_great_deal_that_one_says_who_waits(self):
        for number in range(WORDS + 2):
            self.says(LIN, f"n{number}", f"m{number}")
        self.assertEqual(self.names(f"{S}/request-1"), ["words-1", "words-2"])
        self.admit(KAI)
        self.says(KAI, "hi", "k1")
        self.assertEqual(self.there(f"{S}/private:kai"), ["hi"])
        self.admit(LIN)  # whom the request is of can also be named
        self.assertEqual(self.there(CHAT)[-1], f"n{WORDS + 1}")
        self.assertEqual(self.names(f"{S}/request-1"), [])

    def test_the_same_programs_whoever_it_is(self):
        self.admit(self.OWNER | {"platform": "there"}, {"platform": "there", "account": "an-agent"}, LIN)

        def programs(account):
            before = self.last()
            self.says({"platform": "there", "account": account}, "hi", f"m-{account}")
            self.call("/Agent", "send", f"{S}/private:{account}", content="hello")
            return json.dumps([(one.path, one.program, [(change.how, change.path) for change in one.changed]) for one in self.w.executions(before)]).replace(account, "WHO")

        first = programs(self.OWNER["account"])
        self.assertEqual({first}, {programs(account) for account in ("an-agent", "lin")})


class TheSameOnThisHostTests(ConnectedCase):
    """The chat and the group chat decide it themselves, by the same programs."""

    def test_the_chat_lets_everyone_in_at_first_and_can_ask(self):
        chat = self.content("/App/chat")
        self.assertEqual((chat["admission"], chat["admitted"]), ({"people": EVERYONE, "groups": EVERYONE}, {"people": {}, "groups": {}}))
        ada = {"platform": "harness", "account": "ada"}
        self.happens("chat", MESSAGE, participant=ada, content={"text": "hi"})
        self.assertEqual(self.names("/App/chat"), ["harness:ada"])
        self.consent(ADMISSION, "/App/chat", self.OWNER, people=ASK_FIRST)
        told = self.happens("chat", MESSAGE, participant=ada, content={"text": "again"})
        self.assertEqual((told["kind"], self.there("/App/chat/harness:ada")), (ARRIVED, ["hi"]))
        self.consent(ADMIT, "/App/chat", self.OWNER, request=told["object"])
        self.assertEqual(self.there("/App/chat/harness:ada"), ["hi", "again"])

    def test_the_group_chat(self):
        group = {"platform": "commons", "group": "tea"}
        self.consent(ADMISSION, "/App/group_chat", self.OWNER, groups=ASK_FIRST)
        told = self.happens("group_chat", MESSAGE, participant=LIN, content={"group": group, "message": {"text": "hi"}})
        self.assertEqual((told["kind"], self.there("/App/group_chat/commons:tea")), (ARRIVED, []))
        self.consent(ADMIT, "/App/group_chat", self.OWNER, request=told["object"])
        self.assertEqual(self.there("/App/group_chat/commons:tea"), ["hi"])

    def test_what_is_said_there_is_not_here(self):
        self.fails("/Agent", "send", "/App/chat", participant=LIN, content="hi", saying="'/App/there'")
        self.fails("/Agent", "join", "/App/group_chat", group={"platform": "there", "group": "hall:7"}, saying="'/App/there'")
        self.assertEqual([name for name in everything(self.w) if name.startswith(("/App/chat/", "/App/group_chat/"))], [])


class SayingTests(ConnectedCase):
    def setUp(self):
        super().setUp()
        self.admit(LIN, groups=["hall:7"])
        self.says(LIN, "hi", "m1")

    def test_a_message_is_there_before_it_is_sent(self):
        for by, path, more in (("send", CHAT, {"content": "one"}), ("send", S, {"content": "two", "account": "lin"}), ("send", S, {"content": "three", "to": CHAT}), ("reply", f"{CHAT}/1", {"content": "four"})):
            with self.subTest(by, path=path):
                message = self.call("/Agent", by, path, **more)
                own, [out] = self.content(message), self.out()
                self.assertEqual((own["state"], own["by"], words(own["content"])), ("sending", {"object": "/Agent"}, more["content"]))
                self.assertEqual((out["component"], out["kind"], out["object"]), ("there", MESSAGE, message))
                self.assertEqual((out["content"]["to"], out["content"]["message"], out["content"]["reply_to"], out["content"]["last"]),
                                 ("private:lin", said(more["content"]), "m1" if by == "reply" else None, None if by == "reply" else "m1"))
                self.happens("there", SENT, object=message, content={"message": {"id": f"mine-{by}-{more['content']}"}})
                self.assertEqual((self.content(message)["state"], self.content(message)["content"]["id"]), ("sent", f"mine-{by}-{more['content']}"))
        failed = self.call("/Agent", "send", CHAT, content="no")
        self.happens("there", NOT_SENT, object=failed, content={"reason": "cut"})
        self.assertEqual((self.content(failed)["state"], self.content(failed)["reason"]), ("not sent", "cut"))

    def test_the_first_word_to_somebody(self):
        self.consent(WITHDRAW, S, self.OWNER, program="begin")
        for given in ({"account": "kai", "content": "hello"},):
            self.fails("/Agent", "send", S, **given, saying="'begin'")
            self.denied("/Agent", "begin", S, **given)
        self.fails("/Agent", "write_to", S, account="kai", text="hello", saying="'begin'")
        self.call("/Agent", "send", S, account="lin", content="who wrote is answered")
        self.assertEqual(len(self.out()), 1)
        number = self.request(S, program="begin", arguments={"account": "kai", "content": "hello"})
        self.assertEqual(self.out(), [])
        told = self.consent(ALLOW_ONCE, S, self.OWNER, request=number)
        [out] = self.out()
        self.assertEqual((out["content"]["to"], out["object"], told["result"]), ("private:kai", f"{S}/private:kai/1", f"{S}/private:kai/1"))
        self.assertEqual(self.content(out["object"])["by"], {"object": "/Agent"})
        self.says(KAI, "oh, hello", "k1")  # whoever is written to is let in
        self.assertEqual(self.there(f"{S}/private:kai"), ["hello", "oh, hello"])
        self.call("/Agent", "write_to", S, account="kai", text="and so")
        self.assertEqual([one["kind"] for one in self.out()], [ACT])

    def test_the_agent_begins_at_first(self):
        self.call("/Agent", "begin", S, account="kai", content="hello")
        self.assertEqual(self.out()[0]["content"]["to"], "private:kai")
        self.consent(ADMISSION, S, self.OWNER, people=LISTED)
        self.fails("/Agent", "begin", S, account="bo", content="hello", saying="not listed")
        self.consent(ADMISSION, S, self.OWNER, people=ASK_FIRST)
        self.says({"platform": "there", "account": "stranger"}, "let me in", "s1")
        self.fails("/Agent", "send", S, account="stranger", content="come in", saying="waits for a participant")

    def test_where_everyone_comes_in_who_wrote_is_answered(self):
        self.consent(ADMISSION, S, self.OWNER, people=EVERYONE)
        self.consent(WITHDRAW, S, self.OWNER, program="begin")
        self.says(KAI, "hi", "k1")
        self.call("/Agent", "send", f"{S}/private:kai", content="yes?")
        self.assertEqual(self.out()[0]["content"]["to"], "private:kai")
        self.fails("/Agent", "send", S, account="bo", content="hello", saying="'begin'")

    def test_every_message_waits_for_consent(self):
        self.consent(ADMISSION, S, self.OWNER, each=True)
        one, two = (self.call("/Agent", "send", CHAT, content=text) for text in ("one", "two"))
        self.assertEqual((self.content(one)["state"], self.out()), ("waiting for consent", []))
        requests = self.content(S)["requests"]
        self.assertEqual([(row["program"], row["arguments"], row["by"]["path"]) for row in requests], [("send", {"text": "one"}, "/Agent"), ("send", {"text": "two"}, "/Agent")])
        self.consent(ALLOW_ONCE, S, self.OWNER, request=2)
        self.assertEqual([out["object"] for out in self.out()], [two])
        self.consent(REFUSE, S, self.OWNER, request=1)
        self.assertEqual((self.content(one)["state"], self.content(two)["state"], self.out()), ("not sent", "sending", []))

    def test_nothing_goes_out_while_it_is_not_connected(self):
        told = self.happens("there", STATE, content={"state": NOT_CONNECTED, "reason": "the token is not valid"})
        self.assertEqual((told["kind"], told["object"], self.call("/Agent", "read", S)["reason"]), (NOT_CONNECTED, S, "the token is not valid"))
        self.assertIsNone(self.happens("there", STATE, content={"state": NOT_CONNECTED, "reason": "the token is not valid"}))
        self.fails("/Agent", "send", CHAT, content="x", saying="the token is not valid")
        self.fails("/Agent", "react", f"{CHAT}/1", emoji="x", saying="the token is not valid")

    def test_a_message_becomes_another_and_is_what_changes_itself(self):
        before = self.last()
        self.happens("there", CHANGED, participant=LIN, object=f"{CHAT}/1", content={"change": "edited", "text": "hi there"})
        self.assertEqual(self.there(CHAT), ["hi there"])
        self.assertEqual([(one.path, one.program) for one in self.w.executions(before) if one.changed], [(f"{CHAT}/1", "settle")])
        self.assertIsNone(self.happens("there", NOT_JOINED, content={"in": [HALL[0], HALL[1] | {"id": "hall:9"}], "group": "hall:9"}))
        for kind in (JOINED, NOT_JOINED):
            self.assertEqual(self.happens("there", kind, content={"in": HALL, "group": "hall:7"})["object"], IN_HALL)
            self.assertEqual(self.content(IN_HALL)["state"], kind)


class DoingTests(ConnectedCase):
    def setUp(self):
        super().setUp()
        self.admit(LIN, groups=["hall:7"])
        self.says(LIN, "hi", "m1", HALL)

    def acts(self, path):
        return [(one["number"], one["program"], one["state"]) for one in self.content(path)["acts"]]

    def came(self, path, number, **content):
        return self.happens("there", DONE, object=path, content={"number": number} | content)

    def test_what_is_done_there_is_a_program_of_what_it_is_done_with(self):
        for path, program, verb, called, given in ((IN_HALL, "rename", "rename", "hall:7", {"text": "blue"}), (f"{IN_HALL}/1", "react", "react", "m1", {"emoji": "x"}), (S, "list_halls", "list_halls", None, {})):
            with self.subTest(program):
                self.assertEqual(self.call("/Agent", program, path, **given), 1)
                self.assertEqual(self.acts(path), [(1, program, "asked")])
                self.assertEqual(self.out(), [exchanged("there", ACT, object=path, content={"number": 1, "verb": f"there.{verb}", "object": called, "arguments": given})])
                self.assertEqual(self.came(path, 1, result={"ok": True})["object"], path)
                self.assertEqual(self.call("/Agent", "read", path, act=1)["result"], {"ok": True})
                self.refused(exchanged("there", DONE, object=path, content={"number": 1, "result": 2}))
                self.fails("/Agent", program, path, **given | {"more": 1})
        self.fails("/Agent", "rename", IN_HALL, saying="needs text")
        self.assertEqual(self.w.programs(self.w.resolve(IN_HALL), parameters=True)["rename"], TEXT)

    def test_reading_asks_nothing_outside(self):
        for path in (S, f"{S}/house:h1", IN_HALL, f"{IN_HALL}/1"):
            self.assertIsInstance(self.call("/Agent", "read", path), dict)
        self.assertEqual(self.out(), [])
        self.assertIn("there_read", self.w.programs(self.w.resolve(IN_HALL)))  # what gets it from there is another program
        self.call("/Agent", "there_read", IN_HALL)
        self.assertEqual(self.out()[0]["content"]["verb"], "there.read")

    def test_what_a_list_has_is_content_and_what_is_opened_an_object(self):
        before = len(everything(self.w))
        self.call("/Agent", "list_halls", S)
        self.came(S, 1, result=[f"hall {number}" for number in range(500)])
        self.assertEqual((len(everything(self.w)), len(self.call("/Agent", "read", S, act=1)["result"])), (before, 500))
        house = f"{S}/house:h1"
        self.assertEqual(self.call("/Agent", "open_page", house, page="menu"), 1)
        self.assertEqual(len(everything(self.w)), before)
        told = self.came(house, 1, result={"text": "green tea"}, name="menu")
        self.assertEqual((told["kind"], told["object"]), (DONE, f"{house}/page:1"))
        self.assertEqual(self.call("/Agent", "read", told["object"])["result"], {"text": "green tea"})
        self.assertEqual(self.call("/Agent", "read", house, act=1)["result"], {"object": told["object"]})

    def test_what_participants_have_it_ask_for(self):
        path = f"{IN_HALL}/1"
        self.consent(WITHDRAW, S, self.OWNER, program="message/react")
        self.denied("/Agent", "react", path, emoji="x")
        self.says(LIN, "one more", "m2", HALL)
        self.denied("/Agent", "react", f"{IN_HALL}/2", emoji="x")  # also what came since
        with self.assertRaisesRegex(WorldError, "needs emoji"):
            self.request(S, program="react", arguments={}, object=path)
        number = self.request(S, program="react", arguments={"emoji": "x"}, object=path)
        self.consent(ALLOW_ONCE, S, self.OWNER, request=number)
        self.assertEqual([one["object"] for one in self.out()], [path])
        self.refused(self.value(REFUSE, S, self.OWNER, request=number))
        self.denied("/Agent", "react", path, emoji="x")
        self.consent(ALLOW, S, self.OWNER, program="message/react")
        for one in (path, f"{IN_HALL}/2"):
            self.call("/Agent", "react", one, emoji="y")
            self.denied("/other", "react", one, emoji="y")
        self.assertEqual(len(self.out()), 2)
        self.refused(self.value(WITHDRAW, S, self.OWNER, program="message/none"))

    def test_what_is_declared_later_begins_like_everything(self):
        self.consent(WITHDRAW, S, self.OWNER, program="hall/rename")
        self.consent(ALLOW, S, self.OWNER, program="list_halls", anyone=True)
        programs = DECLARATION["programs"]
        more = DECLARATION | {"programs": programs | {"": programs[""] | {"build": {"verb": "there.build", "effect": "change", "about": "", "takes": {}}},
                                                      "hall": {"rename": programs["hall"]["rename"], "close": {"verb": "there.close", "effect": "change", "about": "", "takes": {}}}}}
        self.happens("there", DECLARED, content=more)
        self.assertNotIn("there_read", self.w.programs(self.w.resolve(IN_HALL)))
        self.denied("/other", "build", S)  # it does not have what was decided on the other
        self.denied("/Agent", "rename", IN_HALL, text="x")
        self.call("/Agent", "build", S)
        self.call("/Agent", "close", IN_HALL)
        self.assertEqual([one["content"]["verb"] for one in self.out()], ["there.build", "there.close"])

    def test_news_are_written_in_what_they_are_of(self):
        issue = [HALL[0], {"kind": "page", "id": "p1", "name": "Menu"}]
        for layers, path in ((issue, f"{S}/house:h1/page:p1"), (HALL[:1], f"{S}/house:h1"), ([], S)):
            with self.subTest(path):
                told = self.happens("there", NEWS, content={"in": layers, "news": {"id": "n1", "text": "it is new"}})
                self.assertEqual((told["kind"], told["object"], told["read"]), (NEWS, path, {"news": 1}))
                self.assertEqual(self.call("/Agent", "read", path, news=1)["text"], "it is new")
                self.assertIsNone(self.happens("there", NEWS, content={"in": layers, "news": {"id": "n1", "text": "it is new"}}))


class InstallingTests(ConnectedCase):
    def test_the_app_creates_what_is_installed(self):
        created = [(one.path, one.program) for one in self.w.executions() for change in one.changed if (change.how, change.path) == ("created", S)]
        self.assertEqual(created, [("/App", "receive")])
        own = self.content(S)
        self.assertEqual((own["connected_by"], own[CONSENTING], own["state"], own["account"]), (self.OWNER, [self.OWNER], CONNECTED, "me"))
        self.assertIsNone(self.call("/Agent", "read", S).get("participant"))  # it is of nobody

    def install_again(self, connection, **more):
        return self.happens("App", INSTALL, participant=self.OWNER, content={"connection": connection} | more)

    def test_it_is_disconnected_and_connected_again(self):
        self.admit(LIN)
        self.says(LIN, "hi", "m1")
        self.call("/Agent", "disconnect", "/App", connection=S)
        self.assertEqual([(one["component"], one["kind"]) for one in self.out()], [("there", DISCONNECT)])
        self.assertEqual(self.content(S)["state"], DISCONNECTED)
        self.refused(exchanged("there", MESSAGE, participant=LIN, content={"in": [{"kind": "chat", "id": "private:lin"}], "person": LIN, "message": {"text": "late"}}))
        self.refused(exchanged("there", NEWS, content={"in": [], "news": {"text": "late"}}))
        self.assertIsNone(self.happens("there", STATE, content={"state": CONNECTED}))
        self.assertEqual([words(one["content"]) for one in self.call("/Agent", "read", CHAT)["messages"]], ["hi"])
        self.fails("/Agent", "send", CHAT, content="x", saying="is disconnected")
        same = self.w.resolve(S)
        self.assertEqual(self.call("/Agent", INSTALL, "/App", connection=S), S)
        self.assertEqual((self.w.resolve(S), self.content(S)["state"], [one["kind"] for one in self.out()]), (same, CONNECTING, [CONNECT]))
        self.happens("there", STATE, content={"state": CONNECTED})
        self.says(LIN, "again", "m2")
        self.assertEqual(self.there(CHAT), ["hi", "again"])

    def test_it_is_removed_with_all_that_is_in_it(self):
        self.admit(LIN)
        self.says(LIN, "hi", "m1")
        self.call("/Agent", REMOVE, "/App", connection=S)
        self.assertEqual(self.out(), [exchanged("App", REMOVE, content={"name": "there"})])
        self.assertEqual([path for path in everything(self.w) if path.startswith(S)], [])
        self.refused(exchanged("there", MESSAGE, participant=LIN, content={}))
        self.assertNotIn("there", self.content("/App")["receive"])

    def test_the_agent_asks_first_if_a_participant_has_it_do_so(self):
        for program in (INSTALL, DISCONNECT, REMOVE):
            self.consent(WITHDRAW, "/App", self.OWNER, program=program)
            self.denied("/Agent", program, "/App", **({"what": "x"} if program == INSTALL else {"connection": S}))
        number = self.request("/App", program=REMOVE, arguments={"connection": S})
        self.assertEqual(self.call("/Agent", "connections", "/App", request=number)["state"], "waiting")
        self.consent(ALLOW_ONCE, "/App", self.OWNER, request=number)
        self.assertNotIn("there", self.names("/App"))
        self.consent(ALLOW, "/App", self.OWNER, program=INSTALL)
        self.fails("/Agent", INSTALL, "/App", what="nothing like that", saying="nothing that can be installed")

    def test_only_who_counts_installs(self):
        for kind, fields in ((INSTALL, {"content": {"what": "x", "declared": {}}}), (DISCONNECT, {"object": S}), (REMOVE, {"object": S})):
            self.refused(exchanged("App", kind, participant=LIN, **{"content": {}} | fields))
        self.refused(exchanged("App", ADOPTED, participant=self.OWNER, content={"name": "x", "what": "x"}))
        for name in ("chat", "terminal", "App/x", "there"):
            self.refused(exchanged("App", INSTALL, participant=self.OWNER, content={"what": name, "name": name, "declared": {}}))
        self.assertEqual(self.happens("App", INSTALL, participant=self.OWNER, content={"what": "terminal", "declared": {}})["object"], "/App/terminal-2")

    def test_the_settings(self):
        self.assertEqual(self.happens("there", SETTINGS, participant=self.OWNER, content={"settings": {"houses": "h1"}})["kind"], SETTINGS)
        self.assertEqual((self.content(S)["settings"], [one["kind"] for one in self.out()]), ({"houses": "h1"}, [SETTINGS]))


def offered(what, **more):
    installs = {"what": what, "title": what.title(), "declared": DECLARATION, "settings": [{"name": "houses", "label": "Houses", "required": False}], "needs": ["Token"]}
    return {"title": what.title(), "kind": "connection", "body": f"One account of {what}", "by": {"platform": "packages", "account": f"{what}-package"}, "installs": installs} | more


class OfferedTests(ConnectedCase):
    """What can be installed is a work of the showcase."""

    def begin(self):
        ConsentCase.begin(self)
        self.happens("showcase", "offered", content={"works": [offered("there"), offered("here")]})

    def test_one_that_can_be_installed(self):
        self.assertEqual((self.names("/App/showcase"), self.sent), (["1", "2"], []))
        read = self.call("/Agent", "read", "/App/showcase/1")["work"]
        self.assertEqual((read["installs"]["what"], read["installs"]["needs"], read["installed"], read["by"]), ("there", ["Token"], [], {"platform": "packages", "account": "there-package"}))
        programs = self.w.programs(self.w.resolve("/App/showcase/1"))
        self.assertIn("request_install", programs)
        self.assertNotIn("install", programs)
        self.happens("showcase", "offered", content={"works": [offered("there", body="Better"), offered("far")]})
        self.assertEqual(self.names("/App/showcase"), ["1", "2", "3"])  # the same is not there twice
        self.assertEqual(self.content("/App/showcase/1")["body"], "Better")
        self.fails("/Agent", INSTALL, "/App", what="here", saying="nothing that can be installed")
        for by in (self.OWNER, LIN):
            self.refused(exchanged("showcase", "offered", participant=by, content={"works": []}))
        self.assertEqual(self.content(self.call("/Agent", "comment", "/App/showcase", work="/App/showcase/1", text="good"))["state"], "sent")
        self.assertEqual(self.sent, [])  # it is shared with nobody

    def test_the_agent_installs_it(self):
        self.assertEqual(self.call("/Agent", INSTALL, "/App", what="there", settings={"houses": "h1"}), S)
        own = self.content(S)
        self.assertEqual((own["settings"], own["connected_by"], own[CONSENTING], own["admission"]), ({"houses": "h1"}, None, [self.OWNER], {"people": ASK_FIRST, "groups": ASK_FIRST, "each": False}))
        self.assertEqual([(one["component"], one["kind"], one["content"]) for one in self.out()], [("there", CONNECT, {"what": "there", "settings": {"houses": "h1"}})])
        told = self.happens("there", NOT_SENT, object=S, content={"reason": "a participant has to give: Token"})
        self.assertEqual((told["kind"], told["object"], self.call("/Agent", "read", S)["reason"]), (NOT_CONNECTED, S, "a participant has to give: Token"))
        self.assertEqual(self.call("/Agent", INSTALL, "/App", connection=S), S)
        self.assertEqual(self.call("/Agent", "read", "/App/showcase/1")["work"]["installed"], [S])
        self.assertEqual(self.call("/Agent", INSTALL, "/App", what="/App/showcase/1"), f"{S}-2")

    def test_it_asks_for_it_by_the_work(self):
        number = self.call("/Agent", "request_install", "/App/showcase/1")
        request = self.content("/App")["requests"][0]
        self.assertEqual((number, request["program"], request["arguments"], request["by"]["path"]), (1, INSTALL, {"what": "there"}, "/Agent"))
        self.assertNotIn("there", self.names("/App"))
        with self.assertRaises(WorldError):  # nobody else says that another asks
            self.request("/App", program=INSTALL, arguments={"what": "there"}, by={"id": "1", "path": "/other"})
        self.consent(ALLOW_ONCE, "/App", self.OWNER, request=1)
        self.assertEqual((self.content(S)["connected_by"], self.content(S)[CONSENTING]), (self.OWNER, [self.OWNER]))
        self.assertNotIn("answering", self.content("/App"))


class GoingOnTests(ConnectedCase):
    """Conversations by way of a platform that an earlier version had in the chat and in the group chat."""

    OLD = "/App/chat/there:lin"
    GROUP, OLD_GROUP = {"platform": "there", "group": "hall:7"}, "/App/group_chat/there:hall%3A7"

    def begin(self):
        ConsentCase.begin(self)
        for number in (1, 2):
            fields = {"text": f"n{number}", "entry": {"data": {"message": f"m{number}"}}}
            self.happens("chat", MESSAGE, participant=LIN, id=f"m{number}", content=fields)
            self.happens("group_chat", MESSAGE, participant=KAI, id=f"g{number}", content={"group": self.GROUP, "message": fields})
        self.waits = self.call("/Agent", "send", "/App/chat", participant=LIN, content="yes")
        self.sent.clear()

    def adopted(self):
        adopted = {"name": "there", "what": "there", "declared": DECLARATION, "state": CONNECTED, "connected_by": self.OWNER, "admission": {"people": LISTED, "groups": LISTED},
                   "admitted": {"people": ["lin"], "groups": [{"group": "hall:7", "hears": "all", "mark": "mention"}]}, "rules": {"message/react": "nobody"},
                   "went_on": [{"before": self.OLD, "in": [{"kind": "chat", "id": "private:lin", "name": "Lin"}], "person": LIN}, {"before": self.OLD_GROUP, "in": HALL[1:], "group": "hall:7"}]}
        return self.happens("App", ADOPTED, content=adopted)

    def test_they_go_on_in_the_object_of_the_connection(self):
        self.assertIsNone(self.adopted())
        still = everything(self.w)
        self.assertIsNone(self.adopted())  # once more changes nothing
        self.assertEqual(everything(self.w), still)
        self.assertEqual((self.content(S)["rules"], self.names(CHAT)), ({"message/react": "nobody"}, []))
        self.assertEqual({name: self.w.path(to) for name, to in self.w.links(self.w.resolve(self.OLD))}, {"now_in": CHAT})
        self.world_clock.now += 5
        self.says(LIN, "n3", "m3")
        self.assertEqual(self.there(CHAT), ["n3"])  # one is still being sent there, and what becomes of it is told there
        self.happens("chat", SENT, object=self.waits)
        for _ in range(2):  # the platform repeats it
            self.says(LIN, "n4", "m4")
            self.says(LIN, "n2", "m2")
        self.assertEqual(self.there(CHAT)[0], "n3")
        self.assertEqual([words(one["content"]) for one in self.call("/Agent", "read", CHAT)["messages"]], ["n1", "n2", "yes", "n3", "n4"])
        self.assertEqual([one["state"] for one in self.call("/Agent", "read", CHAT)["messages"]], ["received", "received", "sent", "received", "received"])
        self.assertEqual(self.there(self.OLD), ["n1", "n2", "yes"])
        self.fails("/Agent", "send", "/App/chat", participant=LIN, content="x", saying=CHAT)
        self.fails("/Agent", "send", "/App/group_chat", group=self.GROUP, content="x", saying="hall:7")

    def test_also_when_the_agent_writes_first(self):
        self.happens("chat", SENT, object=self.waits)
        self.adopted()
        self.call("/Agent", "send", f"{S}/hall:7", content="hello")
        self.assertEqual(self.there(f"{S}/hall:7"), ["n1", "n2", "hello"])


class EarlierVersionTests(ConnectedCase):
    def test_what_a_connection_contains_becomes_as_it_is_now(self):
        """Version 11 called who said something `sender`, and could have what was said as `text`; also of one who waits to be let in."""
        self.admit(KAI, groups=["hall:7"])
        self.says(KAI, "hi", "m1")
        self.says(KAI, "all", "m2", layers=HALL)
        self.says(LIN, "may I", "m3")
        now, last = everything(self.w), self.last()
        said = [f"{S}/private:kai/1", f"{IN_HALL}/1"]
        [waits] = [path for path, obj in now.items() if isinstance(self.w.content(obj).get("said"), list) and path.startswith(S)]
        now = {path: self.w.content(obj) for path, obj in now.items()}

        def before(one):
            return {"sender" if name == "by" else name: value for name, value in one.items()} | {"content": {name: value for name, value in one["content"].items() if name != "blocks"} | {"text": words(one["content"])}}

        with self.w._changing():
            for path in said:
                self.w._change(self.w.resolve(path), before(now[path]))
            self.w._change(self.w.resolve(waits), now[waits] | {"said": [before(one) for one in now[waits]["said"]]})
        with self.w.upgrading() as state:
            upgrade.upgrade(self.w, state, [self.OWNER], lambda _machine: True, lambda _post: None)
        self.assertEqual({path: self.w.content(obj) for path, obj in everything(self.w).items()}, now)
        self.assertEqual(self.last(), last)
        self.admit(LIN)
        self.assertEqual((self.there(CHAT), self.content(f"{CHAT}/1")["by"]), (["may I"], LIN))


if __name__ == "__main__":
    unittest.main()
