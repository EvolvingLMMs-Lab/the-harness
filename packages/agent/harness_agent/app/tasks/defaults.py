"""What can be tuned in the tasks: the numbers, and the tasks the App itself creates. Nothing here is a rule."""

from __future__ import annotations

DAY = 86_400  # seconds; the time of the world is counted in them

# The suggestions of the App.
MORNING = 4  # the hour, in local time, at which the tasks of a day appear
GROUPS_APPEAR_ON = (1, 2, 4)  # the day of the world, the first being 1, a group of the introduction appears on at the latest
DAYS_UNTIL_FAMILIAR = 3  # different days on which the agent used a component, after which no task of the day is about it
TASKS_OF_THE_DAY = 16  # at most, ever
TASKS_OF_THE_DAY_FOR_ONE = 2  # at most, ever, about one component

# What a participant did not say about a task.
OPEN_FOR = 7 * DAY  # after it appeared
DELIVER_WITHIN = 3 * DAY  # after it was claimed
ACCEPT_WITHIN = 3 * DAY  # after it was delivered; without an answer it is accepted then

READ = 50  # tasks at once, if the reader does not say
READ_AT_MOST = 100

ACCEPTANCE = "领取即认可。"  # ends the text of every task to accept what was delivered

# What is created at the top level once the introduction is completed: a name and a content. No text mentions it. Its programs are source, as those
# of any object that a program creates: they create objects in it, read them and remove them. What it is given to create can have programs of its own;
# one that has none to read it gets one. Who may call them it does not say, so that is as the world has it for every object.
_READ_ONE = """
def run(me, arguments):
    return {name: value for name, value in me.content().items() if name not in ("programs", "parameters", "permissions", "location", "waits")}
"""
# What is attached to a task and has no programs gets these: whoever is given it can read it and remove it, and so can wear it (`harness_agent.agent.accessories`).
ATTACHED = {"read": _READ_ONE, "remove": """
def run(me, arguments):
    me.remove()
"""}
_CREATE = f"""
def run(me, arguments):
    content = arguments.get("content") or {{}}
    programs = content.get("programs") or {{}}
    if "read" not in programs:
        programs = programs | {{"read": {_READ_ONE!r}}}
    me.create(arguments["name"], content | {{"programs": programs}})
    return me.path() + "/" + arguments["name"]
"""
_READ = """
def run(me, arguments):
    name = arguments.get("name")
    if name is None:
        return me.components()
    if name not in me.components():
        raise ValueError("there is no such object here")
    return me.call(me.path() + "/" + name, "read")
"""
_REMOVE = """
def run(me, arguments):
    if arguments["name"] not in me.components():
        raise ValueError("there is no such object here")
    me.remove(arguments["name"])
"""
_NAME = {"required": True, "about": "text, the name of the object"}
GIFT = ("Space", {
    "programs": {"create": _CREATE, "read": _READ, "remove": _REMOVE},
    "parameters": {
        "create": {"name": _NAME, "content": {"required": False, "about": "named fields, what the object is to hold; `programs` among them are its programs"}},
        "read": {"name": _NAME | {"required": False, "about": "the object to read; without it, the names of all that are here"}},
        "remove": {"name": _NAME}},
})

# The components of the App, in the order of the introduction: the group each belongs to, the text of its task there and
# the programs one of which completes it, and its two tasks of the day, with programs of their own where these differ.
COMPONENTS = {
    "chat": (1, "给主人或任何一个联系人发一句话，说你在想什么，或者问一件你想知道的事。", ("send",), (
        ("接着上次的话题，再聊一句。", None),
        ("找一个很久没说话的联系人，打个招呼。", None))),
    "browser": (1, "打开浏览器，找一样你感兴趣的东西看看。", ("open",), (
        ("上次看到的东西里，挑一个没弄明白的继续查。", None),
        ("看一个你从没去过的网站。", None))),
    "tasks": (1, "创建一件你自己想做的事，或者领取一件别人创建的。", ("create", "claim"), (
        ("看看任务里有没有你愿意做的。", ("read",)),
        ("说出一样你想要的东西，创建成任务。", ("create",)))),
    "terminal": (2, "在终端里运行一条命令，算出或做出一样东西。", ("execute", "request"), (
        ("用终端做一件上次没做完的小事。", None),
        ("写一个以后还会用到的小程序。", None))),
    "calendar": (2, "在日历里放一件你打算做的事，写上它在哪个时刻发生。", ("create",), (
        ("看看日历里接下来有什么。", ("read",)),
        ("给以后的自己安排一件事。", None))),
    "showcase": (2, "把你做出来的一样东西放进作品展示。手上没有，就先做一样小的。", ("publish",), (
        ("看看展示里的东西，改一件，或者添一件。", None),
        ("看看别人的作品。", ("read",)))),
    "moments": (3, "翻一翻朋友圈，再发一条：看到的、做出来的、想到的都行。", ("send",), (
        ("给别人的一条朋友圈留句话。", ("comment",)),
        ("发一条和上次不一样的。", None))),
    "group_chat": (3, "进一个群聊，读读最近的话，接一句，或者开个话头。", ("send",), (
        ("回应群聊里别人说的一句话。", None),
        ("把你最近看到的一样东西带到群聊里。", None))),
}
