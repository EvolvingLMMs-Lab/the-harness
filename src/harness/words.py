"""What every frontend calls the states, the choices and the things of an agent, declared once in both languages.

    word("life", "paused")                         "Identity paused"
    word("cost", "there", machine="ada@far")       the sentence with what is in it

The terminal chat and the command line read this table (their fixed text is English), and the desktop app reads
`packages/app/ui/static/js/words.js`, which `python tools/words.py` writes from it. A test fails when that file is not
what would be written now. A name that is not here is what a package or a platform calls something: it is shown as it is.

What is composed of these names (a judgment, a request, a workspace) is in `agent_text.py`, `requests.py` and
`workspaces.py`, and for the app in its modules of the same kind; `tests/frontend_cases.json` holds what both say.

Standard library only."""
from __future__ import annotations

# {group: {name: (Chinese, English)}}. `{…}` is filled in where it is shown.
WORDS: dict[str, dict[str, tuple[str, str]]] = {
    # Why an identity takes nothing now, or its model does not execute: `state` and `problem` of /api/agent/life.
    "life": {
        "paused": ("身份已暂停", "Identity paused"), "no model": ("未配置模型", "No model"), "out of quota": ("额度已用完", "Out of quota"),
        "plan limit": ("已到套餐上限", "Plan limit reached"), "not open": ("未运行", "Not running"), "problem": ("模型出错", "Model error"),
        "resets": ("{time} 重置", "resets {time}"),
    },
    "pause": {
        "pause": ("暂停", "Pause"), "resume": ("继续", "Resume"), "ask": ("暂停此身份？", "Pause this identity?"),
        "cost": ("发给它的消息会等到继续时才送达。", "Messages to it wait until it goes on."),
    },
    # A connection of the App: `state` of /api/agent/channels, and how it is decided who comes in there.
    "channel": {
        "connected": ("已连接", "connected"), "connecting": ("正在连接", "connecting"), "not connected": ("没有接上", "not connected"),
        "disconnected": ("已断开", "disconnected"), "unavailable": ("用不了", "unavailable"), "offline": ("离线", "offline"),
        "waiting": ("等着放行", "waiting"), "message": ("{count} 条消息", "{count} message"), "messages": ("{count} 条消息", "{count} messages"),
    },
    "admission": {"ask first": ("先问", "Ask first"), "only those listed": ("只有名单里的", "Only those listed"), "everyone": ("谁都可以", "Everyone")},
    "hears": {"all": ("全部都收", "All messages"), "addressed": ("提到才收", "Mentions only")},
    "comes in": {
        "title": ("谁能进来", "Who comes in"), "people": ("私聊", "Direct messages"), "groups": ("群", "Groups"), "each": ("每条消息发出前先问", "Ask before each message is sent"),
        "admit": ("放行", "Admit"), "refuse": ("拒绝", "Refuse"),
    },
    # What an agent asks the person for, and who may let it do that (/api/agent/consent).
    "rule": {"nobody": ("要先同意", "Ask first"), "agent": ("以后都允许", "Always allow"), "anyone": ("所有对象都允许", "Allowed for all objects")},
    "program": {
        "execute": ("执行命令", "Run commands"), "install": ("安装", "Install"), "disconnect": ("断开", "Disconnect"), "remove": ("移除", "Remove"), "send": ("发消息", "Send messages"),
        "begin": ("先找没说过话的人", "Write to new people"), "admit": ("放行来的人", "Admit people"), "read_request": ("看等着的人说了什么", "Read what people who wait said"), "read": ("读", "Read"),
    },
    "answer": {
        "allow once": ("允许这一次", "Allow once"), "allow": ("以后都允许", "Always allow"), "refuse": ("拒绝", "Refuse"),
        "always commands": ("以后都允许执行命令？", "Always allow commands?"), "always": ("以后都允许“{program}”？", "Always allow “{program}”?"),
    },
    "answered": {"allowed": ("已允许", "Allowed"), "refused": ("已拒绝", "Refused"), "unanswered": ("没有人答", "Nobody answered"), "cancelled": ("已取消", "Cancelled")},
    "consent": {
        "may": ("Agent 能做什么", "What the Agent may do"), "who": ("谁能同意", "Who can approve"), "held": ("恢复运行后生效", "Takes effect on resume"), "failed": ("没有成功", "It did not succeed"),
        "no such name": ("没有这个名字；平台上的人写成 平台:账号", "No such name; write people on a platform as platform:account"), "yourself": ("去掉你自己？", "Remove yourself?"),
    },
    # The one sentence of what it costs, where it is confirmed.
    "cost": {
        "install": ("装上的东西在这台电脑上运行，能做你在这台电脑上能做的任何事。", "What is installed runs on this computer and can do anything you can do on it."),
        "remove": ("里面的内容会一起没有，不能恢复。", "Everything in it is gone, and that cannot be undone."),
        "here": ("同意之后，这条命令能做你在这台电脑上能做的任何事。", "Once allowed, this command can do anything you can do on this computer."),
        "always here": ("之后 Agent 在这里执行命令不再问你；命令能做你在这台电脑上能做的任何事。", "The Agent will run commands here without asking you; they can do anything you can do on this computer."),
        "there": ("这条命令在 {machine} 上执行，能动你在那台机器上的账号能动的一切。", "This command runs on {machine} and can change anything your account there can change."),
        "always there": ("命令在 {machine} 上执行，能动你在那台机器上的账号能动的一切。", "Commands run on {machine} and can change anything your account there can change."),
    },
    # A workspace, and what became of a command there.
    "workspace": {"connected": ("已连接", "Connected"), "disconnected": ("已断开", "Disconnected"), "running": ("运行中", "Running"), "work directory": ("工作目录", "Work directory")},
    "command": {"started": ("运行中", "Running"), "failed": ("失败", "Failed"), "ended": ("退出码 {code}", "Exit {code}"), "by itself": ("由模型自己执行", "By the model itself")},
    # The behavior tree, the blackboard and the records of the memory.
    "item": {
        "signal received": ("收到的信号", "Signal received"), "signal that arrived": ("到达的信号", "Signal that arrived"), "done in a wake that goes on": ("进行中的唤醒做成的", "Done in a wake that goes on"),
        "strongest signal received": ("最强的信号", "Strongest signal received"), "clock event": ("时钟事件", "Clock event"), "clock": ("时钟", "Clock"), "time of day": ("一天里的时刻", "Time of day"),
        "remaining quota": ("剩余额度", "Remaining quota"),
    },
    "tree": {
        "cause": ("任何到达项", "Whatever arrived"), "external event": ("外部事件", "External event"), "no object": ("无对象", "no object"), "or": ("或", "or"),
        "not above": ("不高于", "not above"), "not below": ("不低于", "not below"), "leaf": ("叶", "Leaf"),
        "wake": ("唤醒模型", "Wake the model"), "call": ("调用", "Call"), "nothing": ("无操作", "Nothing"), "own tool": ("自带工具", "Own tool"),
        "rewritten": ("已改写", "Rewritten"), "rewrite": ("改写 {count} 次", "{count} rewrite"), "rewrites": ("改写 {count} 次", "{count} rewrites"), "this tick": ("本次处理", "This tick"),
    },
    "result": {
        "done": ("完成", "Done"), "failed": ("失败", "Failed"), "stopped": ("已停止", "Stopped"), "not begun": ("未开始", "Not begun"), "interrupted": ("中断", "Interrupted"),
        "in progress": ("进行中", "In progress"), "due": ("需要唤醒", "Due"), "not due": ("无需唤醒", "Not due"), "model": ("模型", "Model"),
    },
    # What an agent did for a conversation (/api/agent/steps): how long it took, what each step is and what came of it, and how many there were of each kind.
    "took": {
        "took": ("用时 {time}", "Worked for {time}"), "seconds": ("{seconds} 秒", "{seconds}s"), "minutes": ("{minutes} 分 {seconds} 秒", "{minutes}m {seconds}s"),
        "hours": ("{hours} 小时 {minutes} 分", "{hours}h {minutes}m"),
    },
    "steps": {
        "read": ("读取 {count}", "Read {count}"), "search": ("搜索 {count}", "Searched {count}"), "edit": ("修改 {count}", "Edited {count}"), "execute": ("执行 {count}", "Ran {count}"),
        "web": ("网页 {count}", "Web {count}"), "browser": ("浏览器 {count}", "Browser {count}"), "memory": ("记忆 {count}", "Memory {count}"), "message": ("消息 {count}", "Messages {count}"),
        "calendar": ("日历 {count}", "Calendar {count}"), "task": ("任务 {count}", "Tasks {count}"), "moments": ("动态 {count}", "Moments {count}"), "showcase": ("作品 {count}", "Works {count}"),
        "app": ("连接 {count}", "Connections {count}"), "tree": ("行为树 {count}", "Behavior tree {count}"), "other": ("其他 {count}", "Other {count}"),
        "not done": ("未执行 {count}", "Not done {count}"), "not recorded": ("未记录 {count}", "Not recorded {count}"),
    },
    "step": {
        "read": ("读取", "Read"), "read output": ("读取输出", "Read output"), "search": ("搜索", "Search"), "edit": ("修改", "Edit"), "create": ("新建", "Create"), "delete": ("删除", "Delete"),
        "move": ("移动", "Move"), "permissions": ("修改权限", "Change permissions"), "run": ("执行", "Run"), "open": ("打开", "Open"), "subscribe": ("订阅", "Subscribe to"),
        "unsubscribe": ("取消订阅", "Unsubscribe from"), "write memory": ("写入记忆", "Write memory"), "search memory": ("搜索记忆", "Search memory"), "read memory": ("读取记忆", "Read memory"),
        "create entry": ("新建日程", "Create entry"), "change entry": ("修改日程", "Change entry"), "delete entry": ("删除日程", "Delete entry"), "read calendar": ("查看日历", "Read calendar"),
        "send": ("发送消息", "Send message"), "read messages": ("读取消息", "Read messages"), "read contacts": ("查看联系人", "Read contacts"), "admit": ("放行", "Admit"),
        "read who waits": ("查看等待的人", "Read who waits"), "join": ("加入群", "Join group"), "leave": ("退出群", "Leave group"), "post": ("发布动态", "Post"), "comment": ("评论", "Comment"), "like": ("点赞", "Like"),
        "read moments": ("查看动态", "Read moments"), "publish": ("发布作品", "Publish work"), "remove work": ("移除作品", "Remove work"), "read works": ("查看作品", "Read works"),
        "create task": ("新建任务", "Create task"), "claim": ("领取任务", "Claim task"), "read tasks": ("查看任务", "Read tasks"), "install": ("安装", "Install"), "disconnect": ("断开", "Disconnect"),
        "remove": ("移除", "Remove"), "request": ("请求", "Request"), "read connections": ("查看连接", "Read connections"), "read tree": ("查看行为树", "Read behavior tree"),
        "change tree": ("修改行为树", "Change behavior tree"), "read blackboard": ("查看黑板", "Read blackboard"), "go to": ("前往", "Go to"), "look around": ("查看周围", "Look around"),
        "wear": ("穿戴", "Wear"), "take off": ("取下", "Take off"), "in order": ("依次调用", "Call in order"),
        "think": ("思考", "Think"), "switch mode": ("切换模式", "Switch mode"), "use": ("使用", "Use"),
        "line": ("{count} 行", "{count} line"), "lines": ("{count} 行", "{count} lines"), "waiting": ("等待批准", "Waiting for approval"),
        "working": ("工作中", "Working"), "copy": ("复制原始记录", "Copy raw record"),
        "earlier": ("前面 {count} 步", "{count} earlier steps"), "left out": ("省略 {count} 个字符", "{count} characters left out"),
    },
    # A branch of the conversation.
    "branch": {"from": ("分支自 {title}", "Branched from {title}"), "main": ("主对话", "Main conversation")},
    # What everybody does in the App: tasks, the Showcase, the calendar.
    "task": {
        "open": ("待领取", "Open"), "claimed": ("进行中", "Claimed"), "completed": ("已完成", "Completed"), "expired": ("已过期", "Expired"),
        "sending": ("发送中", "Sending"), "sent": ("已发送", "Sent"), "not sent": ("没有发出", "Not sent"),
    },
    "work": {
        "publishing": ("发布中", "Publishing"), "not published": ("没有发布", "Not published"), "removing": ("移除中", "Removing"),
        "sending": ("发送中", "Sending"), "not sent": ("没有发出", "Not sent"),
    },
    "calendar": {
        "created by you": ("由你创建", "Created by you"), "created by the agent": ("由助手创建", "Created by assistant"), "created by": ("由 {name} 创建", "Created by {name}"),
        "requested": ("受托执行", "Requested task"), "on its own": ("自主执行", "Autonomous run"),
    },
    "participant": {"you": ("你", "You"), "agent": ("助手", "Assistant"), "app": ("App", "App")},
    "quota": {
        "limit": ("24 小时上限", "24-hour limit"), "none": ("不限", "No limit"), "left": ("剩余", "Left"), "fill": ("补满", "Fill up"),
        "range": ("请输入 {least}–{most}，留空为不限", "Enter {least}–{most}, or leave empty for no limit"),
    },
}

# {component: {program: (kind of `steps`, verb of `step`, the arguments that say what it was about, the first that is given)}}. A file is any object that is in none of the components;
# "connected" is every platform that is connected. A program that is not here is a step of the kind "other" by its own name.
PROGRAMS: dict[str, dict[str, tuple[str, str, tuple[str, ...]]]] = {
    "file": {
        "read": ("read", "read", ()), "read_as_text": ("read", "read", ()), "write": ("edit", "edit", ()), "create": ("edit", "create", ("name",)), "remove": ("edit", "delete", ("name",)),
        "change_permissions": ("edit", "permissions", ()),
    },
    "terminal": {"execute": ("execute", "run", ("command",)), "request": ("execute", "run", ("command",)), "read": ("read", "read output", ("number",)), "describe": ("read", "read", ())},
    "browser": {
        "open": ("browser", "open", ("url",)), "search": ("search", "search", ("query",)), "read": ("browser", "read", ("page",)), "describe": ("browser", "read", ()),
        "subscribe": ("browser", "subscribe", ("title", "url")), "unsubscribe": ("browser", "unsubscribe", ("url",)),
    },
    "attachments": {"read": ("read", "read", ()), "read_as_text": ("read", "read", ())},
    "calendar": {
        "create": ("calendar", "create entry", ("text",)), "change": ("calendar", "change entry", ("text", "entry")), "remove": ("calendar", "delete entry", ("entry",)),
        "read": ("calendar", "read calendar", ()),
    },
    "chat": {
        "send": ("message", "send", ("participant",)), "read": ("message", "read messages", ("participant",)), "accounts": ("message", "read contacts", ()),
        "admit": ("message", "admit", ("request",)), "read_request": ("message", "read who waits", ("request",)),
    },
    "group_chat": {
        "send": ("message", "send", ("group",)), "read": ("message", "read messages", ("group",)), "join": ("message", "join", ("group",)), "leave": ("message", "leave", ("group",)),
        "admit": ("message", "admit", ("request",)), "read_request": ("message", "read who waits", ("request",)),
    },
    "connected": {
        "send": ("message", "send", ("to",)), "begin": ("message", "send", ("to",)), "reply": ("message", "send", ()), "read": ("message", "read messages", ()),
        "admit": ("message", "admit", ("request",)), "read_request": ("message", "read who waits", ("request",)), "request": ("app", "request", ("program",)),
    },
    "moments": {
        "send": ("moments", "post", ()), "comment": ("moments", "comment", ("post",)), "like": ("moments", "like", ("post",)), "read": ("moments", "read moments", ("post",)),
        "read_components": ("moments", "read moments", ()), "read_one": ("moments", "read moments", ()),
    },
    "showcase": {
        "publish": ("showcase", "publish", ("title",)), "comment": ("showcase", "comment", ("work",)), "remove": ("showcase", "remove work", ("work",)), "read": ("showcase", "read works", ("work",)),
        "read_as_text": ("showcase", "read works", ()), "summary": ("showcase", "read works", ()), "request_install": ("app", "install", ()),
    },
    "tasks": {"create": ("task", "create task", ("text",)), "claim": ("task", "claim", ("task",)), "read": ("task", "read tasks", ("task",))},
    "app": {
        "connections": ("app", "read connections", ()), "install": ("app", "install", ("title", "what", "connection")), "disconnect": ("app", "disconnect", ("connection",)),
        "remove": ("app", "remove", ("connection",)), "request": ("app", "request", ("program",)),
    },
    "memory": {"create": ("memory", "write memory", ()), "find": ("memory", "search memory", ("text",)), "read": ("memory", "read memory", ("record",))},
    "behavior_tree": {
        "read": ("tree", "read tree", ("node",)), "add": ("tree", "change tree", ("under",)), "change": ("tree", "change tree", ("node",)), "remove": ("tree", "change tree", ("node",)),
        "permit": ("tree", "permissions", ("object",)),
    },
    "blackboard": {"read": ("tree", "read blackboard", ())},
    "agent": {
        "create": ("edit", "create", ("name",)), "move": ("other", "go to", ("step",)), "adjacent_objects": ("other", "look around", ("path",)), "permit": ("other", "permissions", ()),
        "call_in_order": ("other", "in order", ()), "wear": ("other", "wear", ("name",)), "take_off": ("other", "take off", ("name",)), "read": ("other", "read", ()),
    },
}

# The same by the kind that an external agent gives a tool of its own, as the Agent Client Protocol names them.
OWN_TOOLS: dict[str, tuple[str, str]] = {
    "read": ("read", "read"), "search": ("search", "search"), "fetch": ("web", "open"), "edit": ("edit", "edit"), "delete": ("edit", "delete"), "move": ("edit", "move"),
    "execute": ("execute", "run"), "think": ("other", "think"), "switch_mode": ("other", "switch mode"), "other": ("other", "use"),
}


def word(group: str, name, /, language: str = "en", **given) -> str:
    """What `name` of `group` is called; a name that is not in the table is shown as it is."""
    found = WORDS[group].get(name)
    if found is None:
        return str(name or "")
    text = found[0 if language == "zh" else 1]
    return text.format(**given) if given else text
