"""What every frontend calls the states, the choices and the things of an agent, declared once in both languages.

    word("life", "paused")                         "Paused"
    word("cost", "there", machine="ada@far")       the sentence with what is in it

The terminal chat and the command line read this table, and the desktop app reads `packages/app/ui/static/js/words.js`, which
`python tools/words.py` writes from it. A test fails when that file is not what would be written now. A name that is not
here is what a package or a platform calls something: it is shown as it is.

A process says them in one language, English until `speak` sets another: the terminal chat sets that of the settings, and
the command line, whose output is English, sets none. What only a terminal says is in `texts.py`.

What is composed of these names (a judgment, a request, a workspace) is in `agent_text.py`, `requests.py` and
`workspaces.py`, and for the app in its modules of the same kind; `tests/frontend_cases.json` holds what both say.

Standard library only."""
from __future__ import annotations

import locale
import os

# {group: {name: (Chinese, English)}}. `{…}` is filled in where it is shown.
WORDS: dict[str, dict[str, tuple[str, str]]] = {
    # Why an agent takes nothing now, or its model does not execute: `state` and `problem` of /api/agent/life.
    "life": {
        "paused": ("已暂停", "Paused"), "no model": ("未配置模型", "No model"), "out of quota": ("额度已用完", "Out of quota"),
        "plan limit": ("已到套餐上限", "Plan limit reached"), "not open": ("未运行", "Not running"), "problem": ("模型出错", "Model error"),
        "resets": ("{time} 重置", "resets {time}"),
    },
    "pause": {
        "pause": ("暂停", "Pause"), "resume": ("继续", "Resume"), "ask": ("暂停这个伙伴？", "Pause this agent?"),
        "cost": ("发给它的消息会等到继续时才送达。", "Messages to it wait until it goes on."),
    },
    # What became of a message of the person.
    "message": {"sending": ("发送中", "Sending"), "delivered": ("已送达", "Delivered"), "waiting": ("等待中", "Waiting"), "not sent": ("未送达", "Not sent")},
    # A connection of the App: `state` of /api/agent/channels, and how it is decided who comes in there.
    "channel": {
        "connected": ("已连接", "connected"), "connecting": ("正在连接", "connecting"), "not connected": ("没有接上", "not connected"),
        "disconnected": ("已断开", "disconnected"), "unavailable": ("用不了", "unavailable"), "offline": ("离线", "offline"),
        "waiting": ("等着答应", "waiting"), "message": ("{count} 条消息", "{count} message"), "messages": ("{count} 条消息", "{count} messages"),
    },
    "admission": {"ask first": ("先问", "Ask first"), "only those listed": ("只有名单里的", "Only those listed"), "everyone": ("谁都可以", "Everyone")},
    "hears": {"all": ("全部都收", "All messages"), "addressed": ("提到才收", "Mentions only")},
    "comes in": {
        "title": ("谁能进来", "Who comes in"), "people": ("私聊", "Direct messages"), "groups": ("群", "Groups"), "each": ("每条消息发出前先问", "Ask before each message is sent"),
        "admit": ("允许", "Admit"), "refuse": ("拒绝", "Refuse"),
    },
    # What can be the model: an external agent, a provider, a model of this computer (/api/app/found).
    "source": {
        "ready": ("可以用", "Ready"), "installed": ("已安装", "Installed"), "not signed in": ("未登录", "Not signed in"),
        "not installed": ("未安装", "Not installed"), "checking": ("正在检查…", "Checking…"),
    },
    # Why it is not, by the `code` of the failure (`harness.onboarding`), and what to do then.
    "source failed": {
        "not_signed_in": ("{name} 还没有登录", "{name} is not signed in"), "sign_in_failed": ("没有登录上 {name}", "Could not sign in to {name}"),
        "network": ("连不上 {name}", "No connection to {name}"), "plan_limit": ("{name} 已到套餐上限", "{name} has reached its plan limit"),
        "extra_usage": ("{name} 的套餐不包含这种用法", "The {name} plan does not include this use"), "agent_missing": ("还没有安装 {name}", "{name} is not installed"),
        "agent_unavailable": ("没有装好 {name}", "Could not install {name}"), "node_missing": ("安装 {name} 需要 Node.js", "Installing {name} needs Node.js"),
        "package_old": ("这个版本用不了 {name}", "This version cannot use {name}"), "no_key": ("没有填 {name} 的 API Key", "No API key for {name}"),
        "key_refused": ("{name} 不接受这个 Key", "{name} refused the key"), "no_credit": ("{name} 的账户没有余额", "The {name} account has no credit left"),
        "no_model": ("{name} 没有这个模型", "{name} has no such model"), "rate_limited": ("{name} 暂时限制了请求", "{name} is limiting requests"),
        "context_too_long": ("这段对话太长，{name} 放不下", "The conversation is too long for {name}"), "failed": ("{name} 没有回应", "{name} did not answer"),
    },
    "source next": {
        "not_signed_in": ("点“登录”", "Choose Sign in"), "sign_in_failed": ("再登录一次，在打开的网页里完成", "Sign in again and finish on the page that opens"),
        "network": ("检查网络，再试一次", "Check the network, then try again"), "plan_limit": ("等它重置，或换一个", "Wait until it resets, or choose another"),
        "extra_usage": ("在它的账号里看用量设置，或换一个", "See the usage settings of the account, or choose another"), "agent_missing": ("点“安装”", "Choose Install"),
        "agent_unavailable": ("再试一次，或换一个", "Try again, or choose another"), "node_missing": ("从 nodejs.org 装好 Node.js，再试一次", "Install Node.js from nodejs.org, then try again"),
        "package_old": ("更新 Ghost Bot，再打开一次", "Update Ghost Bot, then open it again"), "no_key": ("填上再试", "Enter it, then try again"),
        "key_refused": ("检查它是否完整、是不是这个提供方的", "Check that it is complete and belongs to this provider"), "no_credit": ("充值，或换一个", "Add credit, or choose another"),
        "no_model": ("从列表里选一个", "Choose one from the list"), "rate_limited": ("过一分钟再试", "Try again in a minute"),
        "context_too_long": ("换一个上下文更大的模型", "Choose a model with a larger context window"), "failed": ("再试一次，或换一个", "Try again, or choose another"),
    },
    "source doing": {
        "reading": ("正在读取…", "Loading…"), "installing": ("正在安装 {name}…", "Installing {name}…"), "connecting": ("正在连接 {name}…", "Connecting to {name}…"),
        "opening": ("正在打开登录网页…", "Opening the sign-in page…"), "signing in": ("在打开的网页里完成登录…", "Finish signing in on the page that opened…"),
    },
    # A new agent (`harness_agent.identity.creation` has its fields and what cannot be typed there), and one that is brought here.
    "new agent": {
        "write for me": ("帮我写…", "Write it for me…"), "write": ("生成", "Write"), "more": ("更多", "More"), "create": ("创建", "Create"), "creating": ("正在创建…", "Creating…"),
        "import": ("导入本机的 {name}", "Import {name} from this computer"), "created": ("已创建 {name}", "Created {name}"),
        "workspace not opened": ("已创建 {name}，工作区没有打开", "Created {name}. The workspace was not opened"), "keep working": ("开机后继续工作", "Keep working after restart"),
    },
    # Why it is not made, by the `code` of the failure where that says more than that it was not.
    "new agent failed": {
        "not created": ("没有创建成功，再试一次", "It was not created. Try again"), "not written": ("没有写成，再试一次", "It was not written. Try again"),
        "folder not opened": ("没有打开文件夹，再试一次", "The folder was not opened. Try again"),
        "not imported": ("没有导入，检查来源，再试一次", "It was not imported. Check the source, then try again"), "unreachable": ("连不上 Ghost Bot，再试一次", "No connection to Ghost Bot. Try again"),
        "workspace_refused": ("个人空间不能用这个文件夹，换一个空文件夹", "This folder cannot be its own folder. Choose an empty one"),
    },
    # What an agent asks the person for, and who may let it do that (/api/agent/consent).
    "rule": {"nobody": ("先问我", "Ask first"), "agent": ("不用问", "Don't ask"), "anyone": ("所有对象都允许", "Allowed for all objects")},
    "program": {
        "execute": ("执行命令", "Run commands"), "install": ("安装", "Install"), "disconnect": ("断开", "Disconnect"), "remove": ("移除", "Remove"), "send": ("发消息", "Send messages"),
        "begin": ("先找没说过话的人", "Write to new people"), "admit": ("让来的人进来", "Admit people"), "read_request": ("看等着的人说了什么", "Read what people who wait said"), "read": ("读", "Read"),
    },
    "answer": {
        "allow once": ("允许这一次", "Allow once"), "allow": ("以后都允许", "Always allow"), "refuse": ("拒绝", "Refuse"),
        "always commands": ("以后都允许执行命令？", "Always allow commands?"), "always": ("以后都允许“{program}”？", "Always allow “{program}”?"),
    },
    "answered": {"allowed": ("已允许", "Allowed"), "refused": ("已拒绝", "Refused"), "unanswered": ("没有人答", "Nobody answered"), "cancelled": ("已取消", "Cancelled")},
    "consent": {
        "may": ("它能做什么", "What it may do"), "who": ("谁能答应", "Who can approve"), "held": ("恢复运行后生效", "Takes effect on resume"), "failed": ("没有成功", "It did not succeed"),
        "no such name": ("没有这个名字；平台上的人写成 平台:账号", "No such name; write people on a platform as platform:account"), "yourself": ("去掉你自己？", "Remove yourself?"),
    },
    # The fields of a rule of a setting (kind "rules"), and what can be chosen in them.
    "rules": {
        "level": ("怎么处理", "Level"), "kind": ("种类", "Kind"), "action": ("动作", "Action"), "match": ("程序、主机或文件夹", "Program, host or folder"),
        "app": ("应用", "App"), "window": ("窗口", "Window"), "workspace": ("在哪里", "Where"), "agent": ("伙伴", "Agent"), "session": ("对话", "Conversation"),
        "idle_seconds": ("你离开多少秒后", "Seconds you are away"), "pointer": ("指针", "Pointer"), "drag": ("拖动", "Drag"), "keyboard": ("键盘", "Keyboard"),
        "clipboard": ("剪贴板", "Clipboard"), "foreground": ("切到前面", "Bring to front"), "desktop": ("桌面", "Desktop"), "apps": ("后台应用", "Background apps"),
        "display": ("它自己的显示器", "A display of its own"), "command": ("命令", "Command"), "network": ("联网", "Network"), "write": ("写文件", "Write files"),
    },
    # The one sentence of what it costs, where it is confirmed.
    "cost": {
        "install": ("装上的东西在这台电脑上运行，能做你在这台电脑上能做的任何事。", "What is installed runs on this computer and can do anything you can do on it."),
        "remove": ("里面的内容会一起没有，不能恢复。", "Everything in it is gone, and that cannot be undone."),
        "here": ("之后它在这里执行命令不再问你；命令能做你在这台电脑上能做的任何事。", "It will run commands here without asking you; they can do anything you can do on this computer."),
        "there": ("命令在 {machine} 上执行，能动你在那台机器上的账号能动的一切。", "Commands run on {machine} and can change anything your account there can change."),
    },
    # A workspace, and what became of a command there.
    "workspace": {"connected": ("已连接", "Connected"), "disconnected": ("已断开", "Disconnected"), "running": ("运行中", "Running"), "work directory": ("个人空间", "Own folder")},
    "command": {"started": ("运行中", "Running"), "failed": ("失败", "Failed"), "ended": ("退出码 {code}", "Exit {code}"), "by itself": ("由模型自己执行", "By the model itself")},
    # The behavior tree, the blackboard and the records of the memory.
    "item": {
        "signal received": ("收到的信号", "Signal received"), "signal that arrived": ("来了信号", "Signal arrived"), "done in a wake that goes on": ("手上的事有进展", "Progress in its work"),
        "strongest signal received": ("最强的信号", "Strongest signal received"), "clock event": ("时钟事件", "Clock event"), "clock": ("时钟", "Clock"), "time of day": ("一天里的时刻", "Time of day"),
        "remaining quota": ("剩余额度", "Remaining quota"),
    },
    "tree": {
        "cause": ("任何到达项", "Whatever arrived"), "external event": ("外部事件", "External event"), "no object": ("无对象", "no object"), "or": ("或", "or"), "any": ("任一", "any"),
        "not above": ("不高于", "not above"), "not below": ("不低于", "not below"), "strength": ("强度", "strength"), "leaf": ("叶", "Leaf"),
        "root": ("行为树", "Behavior tree"), "Selector": ("选择", "Selector"), "Sequence": ("顺序", "Sequence"), "Parallel": ("并行", "Parallel"), "context": ("写入上下文", "Add to context"),
        "wake": ("唤醒模型", "Wake the model"), "call": ("调用", "Call"), "nothing": ("无操作", "Nothing"), "own tool": ("自带工具", "Own tool"),
        "learned": ("成长", "Learned"), "rewritten": ("已改写", "Rewritten"), "rewrite": ("改写 {count} 次", "{count} rewrite"), "rewrites": ("改写 {count} 次", "{count} rewrites"), "this tick": ("本次处理", "This tick"),
    },
    # What an object that the Agent or the App contains is called, by its name there.
    "object": {
        "chat": ("消息", "Messages"), "group_chat": ("群聊", "Group chats"), "browser": ("浏览器", "Browser"), "terminal": ("终端", "Terminal"), "moments": ("动态", "Moments"),
        "calendar": ("日历", "Calendar"), "showcase": ("作品", "Showcase"), "tasks": ("任务", "Tasks"), "memory": ("记忆", "Memory"), "behavior_tree": ("行为树", "Behavior tree"),
        "blackboard": ("黑板", "Blackboard"),
    },
    # What happened outside, as the App says it: `<object>/<kind>`.
    "event": {
        "chat/message": ("来了消息", "Message arrived"), "chat/changed": ("消息有改动", "Message changed"), "chat/kept": ("补来以前的消息", "Earlier messages arrived"),
        "chat/sent": ("消息已发出", "Message sent"), "chat/not sent": ("消息没有发出", "Message not sent"),
        "group_chat/message": ("群里来了消息", "Group message arrived"), "group_chat/joined": ("已加入群", "Joined a group"),
        "moments/post": ("有新动态", "New moment"), "moments/comment": ("有新回复", "New reply"), "moments/like": ("有人点赞", "New like"),
        "showcase/work": ("有新作品", "New work"), "showcase/comment": ("作品有新评论", "New comment on a work"), "showcase/remove": ("作品已移除", "Work removed"),
        "calendar/create": ("新建了日程", "Event created"), "calendar/change": ("日程有改动", "Event changed"), "calendar/remove": ("日程已移除", "Event removed"),
        "tasks/create": ("新建了任务", "Task created"), "tasks/claim": ("任务已领取", "Task claimed"), "tasks/told": ("任务有变化", "Task changed"),
        "browser/opened": ("网页已打开", "Page opened"), "browser/not opened": ("网页没有打开", "Page not opened"), "browser/new item": ("订阅有更新", "New item in a subscription"),
        "terminal/ended": ("命令已结束", "Command ended"), "terminal/failed": ("命令没有完成", "Command failed"),
        "other": ("{object}有变化", "{object} changed"),
    },
    # What a call is given, by the name of it.
    "given": {
        "text": ("内容", "Text"), "content": ("内容", "Content"), "title": ("标题", "Title"), "to": ("给", "To"), "time": ("时间", "Time"), "record": ("记忆", "Memory"),
        "command": ("命令", "Command"), "query": ("搜索", "Search"), "url": ("网址", "URL"), "object": ("对象", "Object"), "node": ("节点", "Node"),
    },
    "result": {
        "done": ("完成", "Done"), "failed": ("失败", "Failed"), "stopped": ("已停止", "Stopped"), "not begun": ("未开始", "Not begun"), "interrupted": ("中断", "Interrupted"),
        "in progress": ("进行中", "In progress"), "due": ("需要唤醒", "Due"), "not due": ("无需唤醒", "Not due"), "model": ("模型", "Model"),
        # Why a program did not do what it was called for (`why` of /api/agent/steps).
        "no file": ("文件不存在", "File does not exist"), "no object": ("不存在", "Does not exist"), "no program": ("没有这个程序", "No such program"), "arguments": ("参数不对", "Wrong arguments"),
    },
    # What an agent did for a conversation (/api/agent/steps): how long it took, what each step is and what came of it, and how many there were of each kind.
    "took": {
        "took": ("用时 {time}", "Worked for {time}"), "seconds": ("{seconds} 秒", "{seconds}s"), "minutes": ("{minutes} 分 {seconds} 秒", "{minutes}m {seconds}s"),
        "hours": ("{hours} 小时 {minutes} 分", "{hours}h {minutes}m"),
    },
    "steps": {
        "read": ("读取 {count}", "Read {count}"), "search": ("搜索 {count}", "Searched {count}"), "edit": ("修改 {count}", "Edited {count}"), "execute": ("执行 {count}", "Ran {count}"),
        "web": ("网页 {count}", "Web {count}"), "app": ("连接 {count}", "Connections {count}"), "other": ("其他 {count}", "Other {count}"),
        "not done": ("未执行 {count}", "Not done {count}"), "not recorded": ("未记录 {count}", "Not recorded {count}"),
    },
    # What a program or a tool does, said before what it is about; and in `alone` where nothing follows. Which program does what is in `PROGRAMS`.
    "step": {
        "read": ("读取", "Read"), "read output": ("读取输出", "Read output"), "search": ("搜索", "Search"), "edit": ("修改", "Edit"), "create": ("新建", "Create"), "delete": ("删除", "Delete"),
        "move": ("移动", "Move"), "permissions": ("修改权限", "Change permissions"), "run": ("执行", "Run"), "open": ("打开", "Open"), "search web": ("搜索网页", "Search web"),
        "subscribe": ("订阅", "Subscribe to"), "unsubscribe": ("取消订阅", "Unsubscribe from"),
        "write memory": ("写入记忆", "Write memory"), "search memory": ("搜索记忆", "Search memory"), "read memory": ("读取记忆", "Read memory"),
        "create event": ("新建日程", "Create event"), "change event": ("修改日程", "Change event"), "remove event": ("移除日程", "Remove event"), "read calendar": ("查看日历", "Read calendar"),
        "send": ("发消息", "Send message"), "send to group": ("发群消息", "Send to group"), "read messages": ("读取消息", "Read messages"), "read contacts": ("查看联系人", "Read contacts"),
        "admit": ("允许", "Admit"), "read who waits": ("查看等待的人", "Read who waits"), "join": ("加入群", "Join group"), "leave": ("退出群", "Leave group"),
        "post": ("发动态", "Post moment"), "comment moment": ("回复动态", "Reply to moment"), "like": ("点赞", "Like moment"), "read moments": ("查看动态", "Read moments"),
        "publish": ("发布作品", "Publish work"), "comment work": ("评论作品", "Comment on work"), "remove work": ("移除作品", "Remove work"), "read works": ("查看作品", "Read works"),
        "create task": ("新建任务", "Create task"), "claim": ("领取任务", "Claim task"), "read tasks": ("查看任务", "Read tasks"), "install": ("安装", "Install"), "disconnect": ("断开", "Disconnect"),
        "remove": ("移除", "Remove"), "request": ("请求", "Request"), "read connections": ("查看连接", "Read connections"), "read blackboard": ("查看黑板", "Read blackboard"),
        "read tree": ("查看行为树", "Read behavior tree"), "add node": ("新增节点", "Add node"), "change node": ("修改节点", "Change node"), "remove node": ("移除节点", "Remove node"),
        "go to": ("移动到", "Go to"), "look around": ("查看周围", "Look around"), "wear": ("穿戴", "Wear"), "take off": ("取下", "Take off"), "in order": ("依次调用", "Call in order"),
        "write facts": ("写入当前情况", "Add facts"), "write programs": ("写入可用程序", "Add programs"), "write container": ("写入所在位置", "Add where it is"),
        "write records": ("写入相关记忆", "Add memories"), "write wakes": ("写入其他唤醒", "Add other wakes"), "write cause": ("写入起因", "Add cause"),
        "write came": ("写入到达内容", "Add what came"), "write record": ("写入固定记忆", "Add one memory"), "write text": ("写入文字", "Add text"),
        "think": ("思考", "Think"), "switch mode": ("切换模式", "Switch mode"), "use": ("使用", "Use"),
        "line": ("{count} 行", "{count} line"), "lines": ("{count} 行", "{count} lines"), "waiting": ("等待批准", "Waiting for approval"),
        "working": ("工作中", "Working"), "copy": ("复制原始记录", "Copy raw record"),
        "earlier": ("前面 {count} 步", "{count} earlier steps"), "left out": ("省略 {count} 个字符", "{count} characters left out"),
    },
    "alone": {"run": ("执行命令", "Run command"), "open": ("打开网页", "Open page")},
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
        "task": ("任务", "Task"), "reminder": ("提醒", "Reminder"), "goal": ("目标", "Goal"), "plan": ("打算", "Plan"),
        "no repeat": ("不重复", "Does not repeat"), "daily": ("每天", "Every day"), "weekly": ("每周", "Every week"),
        "paused": ("已暂停", "Paused"), "asleep": ("已休眠", "Asleep"),
        # What is asked before an entry that repeats is deleted: it goes with all of its times.
        "delete repeated": ("删除全部重复的“{name}”？", "Delete all occurrences of “{name}”?"), "delete all": ("全部删除", "Delete all"),
        "not one deleted": ("不能只删这一次。", "It cannot be deleted for one occurrence only."),
    },
    # How what was on the calendar ended.
    "outcome": {
        "done": ("完成", "done"), "refused": ("拒绝", "refused"), "failed": ("失败", "failed"), "cancelled": ("取消", "cancelled"), "unknown": ("不确定", "unknown"),
        "pending": ("进行中", "in progress"), "missed": ("错过", "missed"),
    },
    # What was paid for besides a conversation.
    "spent on": {
        "learning": ("学习", "Learning"), "task": ("任务", "Task"), "skill": ("技能", "Skill"), "title": ("标题生成", "Titles"), "other": ("其他", "Other"),
    },
    # What an MCP server is now.
    "server": {
        "off": ("已关闭", "off"), "waiting": ("等待登录", "waiting for sign-in"), "sign_in": ("需要登录", "sign-in needed"), "untested": ("未测试", "not tested"),
        "failed": ("连接失败", "failed"), "tools": ("{count} 个工具", "{count} tools"),
    },
    # What a module brings, by the keys of its manifest, and the facts of it (packages/describe.py).
    "brings": {
        "kinds": ("环境种类", "Kinds of environment"), "embodiments": ("环境", "Environments"), "skills": ("技能", "Skills"), "agent_skills": ("Agent 技能", "Agent Skills"),
        "benches": ("评测", "Benchmarks"), "services": ("服务", "Services"), "spaces": ("渠道", "Channels"), "prompts": ("提示词", "Prompts"), "profiles": ("配置", "Profiles"),
        "experiments": ("实验", "Experiments"), "libraries": ("记忆库", "Libraries"), "pages": ("页面", "Pages"), "identity": ("伙伴", "Agents"), "settings": ("设置", "Settings"),
        "config_keys": ("配置项", "Configuration keys"), "commands": ("命令", "Commands"), "agents": ("外部 Agent", "External agents"), "host": ("后台", "Background"),
        "workspaces": ("工作区", "Workspaces"),
    },
    "module fact": {
        "name": ("名称", "Name"), "version": ("版本", "Version"), "scope": ("范围", "Scope"), "on": ("启用", "On"), "source": ("来源", "Source"), "provides": ("提供", "Provides"),
        "problem": ("问题", "Problem"), "installed": ("已安装", "Installed"), "summary": ("简介", "Summary"), "depends": ("依赖", "Depends on"),
        "services": ("能启动的服务", "Services it can start"), "environment": ("会安装的环境", "Installs an environment for"), "skill": ("为技能安装", "Installs for the skill"),
        "commands": ("命令", "Commands"), "code": ("含 Python 代码", "Contains Python code"), "platforms": ("运行于", "Runs on"), "versions": ("版本", "Versions"),
        "registry": ("目录", "Registry"),
    },
    # What stays on this computer when an agent is shared, by what the preview says of it.
    "kept here": {
        "private key": ("私钥", "Private key"), "channel credentials (channels/, places.json)": ("渠道的凭据", "Channel credentials"), "model keys": ("模型的密钥", "Model keys"),
        "the world: conversations, memory, behavior tree, calendar": ("对话、记忆、行为树、日历", "Conversations, memory, behavior tree, calendar"), "spending": ("花费", "Spending"),
    },
    "participant": {"you": ("你", "You"), "agent": ("助手", "Assistant"), "app": ("App", "App")},
    "quota": {
        "limit": ("24 小时上限", "24-hour limit"), "none": ("不限", "No limit"), "left": ("现在可用", "Available now"), "fill": ("补满", "Fill up"),
        "range": ("请输入 {least}–{most}，留空为不限", "Enter {least}–{most}, or leave empty for no limit"),
    },
}

# The kinds of steps in the order in which they are counted: one that is not in `steps` is called as the `object` of that name.
KINDS = ("read", "search", "edit", "execute", "web", "browser", "memory", "chat", "calendar", "tasks", "moments", "showcase", "app", "behavior_tree", "other", "not done", "not recorded")

# {component: {program: (a kind of `KINDS`, verb of `step`, the arguments that say what it was about, the first that is given)}}. A file is any object that is in none of the components;
# "connected" is every platform that is connected. A program that is not here is a step of the kind "other" by its own name.
PROGRAMS: dict[str, dict[str, tuple[str, str, tuple[str, ...]]]] = {
    "file": {
        "read": ("read", "read", ()), "read_as_text": ("read", "read", ()), "write": ("edit", "edit", ()), "create": ("edit", "create", ("name",)), "remove": ("edit", "delete", ("name",)),
        "change_permissions": ("edit", "permissions", ()),
    },
    "terminal": {"execute": ("execute", "run", ("command",)), "request": ("execute", "run", ("command",)), "read": ("read", "read output", ("number",)), "describe": ("read", "read", ())},
    "browser": {
        "open": ("browser", "open", ("url",)), "search": ("search", "search web", ("query",)), "read": ("browser", "read", ("page",)), "describe": ("browser", "read", ()),
        "subscribe": ("browser", "subscribe", ("title", "url")), "unsubscribe": ("browser", "unsubscribe", ("url",)),
    },
    "attachments": {"read": ("read", "read", ()), "read_as_text": ("read", "read", ())},
    "calendar": {
        "create": ("calendar", "create event", ("text",)), "change": ("calendar", "change event", ("text", "entry")), "remove": ("calendar", "remove event", ("entry",)),
        "read": ("calendar", "read calendar", ()),
    },
    "chat": {
        "send": ("chat", "send", ("participant",)), "read": ("chat", "read messages", ("participant",)), "accounts": ("chat", "read contacts", ()),
        "admit": ("chat", "admit", ("request",)), "read_request": ("chat", "read who waits", ("request",)),
    },
    "group_chat": {
        "send": ("chat", "send to group", ("group",)), "read": ("chat", "read messages", ("group",)), "join": ("chat", "join", ("group",)), "leave": ("chat", "leave", ("group",)),
        "admit": ("chat", "admit", ("request",)), "read_request": ("chat", "read who waits", ("request",)),
    },
    "connected": {
        "send": ("chat", "send", ("to",)), "begin": ("chat", "send", ("to",)), "reply": ("chat", "send", ()), "read": ("chat", "read messages", ()),
        "admit": ("chat", "admit", ("request",)), "read_request": ("chat", "read who waits", ("request",)), "request": ("app", "request", ("program",)),
    },
    "moments": {
        "send": ("moments", "post", ()), "comment": ("moments", "comment moment", ("post",)), "like": ("moments", "like", ("post",)), "read": ("moments", "read moments", ("post",)),
        "read_components": ("moments", "read moments", ()), "read_one": ("moments", "read moments", ()),
    },
    "showcase": {
        "publish": ("showcase", "publish", ("title",)), "comment": ("showcase", "comment work", ("work",)), "remove": ("showcase", "remove work", ("work",)), "read": ("showcase", "read works", ("work",)),
        "read_as_text": ("showcase", "read works", ()), "summary": ("showcase", "read works", ()), "request_install": ("app", "install", ()),
    },
    "tasks": {"create": ("tasks", "create task", ("text",)), "claim": ("tasks", "claim", ("task",)), "read": ("tasks", "read tasks", ("task",))},
    "app": {
        "connections": ("app", "read connections", ()), "install": ("app", "install", ("title", "what", "connection")), "disconnect": ("app", "disconnect", ("connection",)),
        "remove": ("app", "remove", ("connection",)), "request": ("app", "request", ("program",)),
    },
    "memory": {"create": ("memory", "write memory", ()), "find": ("memory", "search memory", ("text",)), "read": ("memory", "read memory", ("record",))},
    "behavior_tree": {
        "read": ("behavior_tree", "read tree", ("node",)), "add": ("behavior_tree", "add node", ("under",)), "change": ("behavior_tree", "change node", ("node",)), "remove": ("behavior_tree", "remove node", ("node",)),
        "permit": ("behavior_tree", "permissions", ("object",)),
    },
    "blackboard": {"read": ("behavior_tree", "read blackboard", ())},
    "agent": {
        "create": ("edit", "create", ("name",)), "move": ("other", "go to", ("step",)), "adjacent_objects": ("other", "look around", ("path",)), "permit": ("other", "permissions", ()),
        "call_in_order": ("other", "in order", ()), "wear": ("other", "wear", ("name",)), "take_off": ("other", "take off", ("name",)), "read": ("other", "read", ()),
        # With these the nodes write what the model is given.
        "write_facts": ("other", "write facts", ()), "write_programs": ("other", "write programs", ()), "write_container": ("other", "write container", ()), "write_records": ("other", "write records", ()),
        "write_wakes": ("other", "write wakes", ()), "write_cause": ("other", "write cause", ()), "write_came": ("other", "write came", ()), "write_record": ("other", "write record", ("record",)),
        "write": ("other", "write text", ()),
    },
}

# The same by the kind that an external agent gives a tool of its own, as the Agent Client Protocol names them.
OWN_TOOLS: dict[str, tuple[str, str]] = {
    "read": ("read", "read"), "search": ("search", "search"), "fetch": ("web", "open"), "edit": ("edit", "edit"), "delete": ("edit", "delete"), "move": ("edit", "move"),
    "execute": ("execute", "run"), "think": ("other", "think"), "switch_mode": ("other", "switch mode"), "other": ("other", "use"),
}


_spoken = "en"


def speak(language: str) -> None:
    """Say everything in `language` from now on: "zh", or English."""
    global _spoken
    _spoken = "zh" if language == "zh" else "en"


def spoken() -> str:
    return _spoken


def lang_of(values: dict | None = None) -> str:
    """The language that the settings say, that of the computer when they say none: "zh" or "en", which is read where there is no
    translation into the one that is set."""
    choice = str(((values or {}).get("general") or {}).get("language") or "system").strip().lower()
    if choice == "system":
        choice = os.environ.get("LC_ALL") or os.environ.get("LANG") or locale.getlocale()[0] or ""
    return "zh" if choice.lower().startswith(("zh", "chinese")) else "en"  # Windows says Chinese (Simplified)_China


def word(group: str, name, /, language: str | None = None, **given) -> str:
    """What `name` of `group` is called, in `language` if it is not that of the process; a name that is not in the table is
    shown as it is."""
    found = WORDS[group].get(name)
    if found is None:
        return str(name or "")
    text = found[0 if (language or _spoken) == "zh" else 1]
    return text.format(**given) if given else text
