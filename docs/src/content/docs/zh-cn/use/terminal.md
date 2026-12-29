---
title: "在终端里使用"
description: "终端聊天：输入和发送、它做事时显示什么、批准、全部快捷键和命令、自定义按键，以及每种终端需要什么。"
---

```bash
the-harness
```

`the-harness` 在你的终端里打开和 agent 的对话，也可以通过 SSH 使用。它和应用里的是同一个对话。用过 Claude Code 的话，你已经会用了：The Harness 有同样功能的地方，按键、命令和它们的名字都一样。第一次运行会问用哪个模型（[安装](/docs/zh-cn/getting-started/install/#连接模型)）；之后对话打开，输入框上方是版本、模型和目录。

带上 `--folder`、`--workspace` 或 `--agent` 时，打开的是一个**会话**：一件有结束的任务（[会话](/docs/zh-cn/use/sessions/)）。只在会话里有的，下面都会注明。

## 输入和发送

| 要做的事 | 按键 |
|---|---|
| 发送消息 | Enter |
| 换行 | Shift+Enter、Ctrl+J、Alt+Enter，或者 `\` 加 Enter |
| 粘贴多行 | 直接粘贴：粘贴不会触发发送。超过三行或 800 个字符时显示成 `[Pasted text #1 +120 lines]`，发送时带上全文 |
| 附上剪贴板里的图片 | Windows 上 Alt+V，其它系统 Ctrl+V：显示成 `[Image #1]` |
| 引用这个目录下的文件 | `@`；Tab 补全 |
| 在这里运行一条命令并把输出交给 agent | `!command`（`!!command` 只运行） |
| 运行对话的命令 | `/` 加名字：列表随输入过滤，Tab 或 Enter 选中 |
| 查看按键 | 在空的输入框里按 `?` |

Ctrl+J 和 `\` 加 Enter 在任何终端里都能换行。Shift+Enter 取决于终端：见[终端](#终端)。

输入框像 shell 的命令行那样编辑：Ctrl+A、Ctrl+E 到行首、行尾，Ctrl+K、Ctrl+U 删到行尾、行首，Ctrl+W 删到前一个空白，Ctrl+Y 贴回刚才删掉的内容，Alt+Y 在更早删掉的内容里轮换，Alt+B、Alt+F 移动一个词，Alt+D、Alt+Backspace（或 Ctrl+Backspace）删除一个词，Ctrl+_ 撤销。一个词是一串字母和数字，所以在 `src/utils/foo.ts` 里 Alt+B 依次停在 `ts`、`foo`、`utils`、`src`；Ctrl+W 一次删掉整个路径。这些编辑键不能改绑。

上下键先在草稿的各行之间移动。到第一行或最后一行，才翻你在这个目录里发过的消息，包括以前的会话；连续两次相同的消息只记一条。用 Ctrl+C 或 Esc Esc 清掉的草稿，按上键能找回。Ctrl+R 搜索所有目录的消息：边打边匹配，再按 Ctrl+R 找更早的，Tab 或 Esc 留下这条继续编辑，Enter 直接发送，Ctrl+C 回到原来输入的内容。

## 它在做事的时候

输入框上方有一行说明它在做事、已经多久、怎么停下。做完的每一步是一行，如 `● 读取 notes.md`，下面跟着结果；失败标红，连续的读取合成一行。回复随它写出来而出现。

- **Esc** 停下它正在为你做的事。已经做完的保留。
- **这时发出的消息**立刻送达。agent 暂停或没有模型时，你的消息列在输入框上方，它继续时收到。
- **Ctrl+C** 停下这一回合；没有在做事时清空输入，再按一次退出。**Ctrl+D** 在有文字时删除光标后的字符；输入框为空时按第二次退出。
- **Ctrl+O** 打开详细记录：每条消息和它的时间，每一步的参数、输出、用时和用的模型；在会话里是每一步的全部内容，带每次调用用的模型和 token 数。Ctrl+E 显示全部。`q`、Esc、Ctrl+C 或 Ctrl+O 关闭。
- **Ctrl+T** 在会话里打开时间线：每个独立做事的部分一行，上方是时间轴。`+`、`-` 缩放，`0` 显示整次运行。
- **Shift+Tab** 在“执行命令要先同意”和“执行命令不用问”之间切换，管的是你所在的地方：工作目录，或者打开着窗口的那个工作区。它和 app 输入框下面的那一项是同一个设置；改成不用问之前要确认一次。在会话里，它轮换一步什么时候要等你批准：每次都问、每个对话问一次、不问直接允许、一律不允许。输入框下面那一行写着现在是哪一种。
- **Alt+P** 换模型，不清空已经输入的内容。

退出对话不会停掉 agent。退出时会说明这一点，以及怎么回来（`the-harness`）、怎么停掉它（`the-harness host stop`）。

输入框下方：左边是提示，右边依次是身份、它停下时的原因、打开的是哪个分支或工作区、模型和思考强度、今天的花费，以及 24 小时上限（设了才有）。宽度放不下的不显示。再下面一行写着执行命令要不要先同意。

## 工作区

`/workspaces` 列出主对话和这个 agent 的[工作区](/docs/zh-cn/concepts/resident-agent/#工作区)，带状态和位置。Enter 打开一个。

| 要做的事 | 输入 |
|---|---|
| 打开一个工作区的窗口 | `/workspaces papers` |
| 连接一个文件夹，或另一台机器上的文件夹 | `/workspaces connect ~/papers`、`/workspaces connect ada@build:~/repo` |
| 断开 | `/workspaces disconnect papers` |
| 回到主对话 | `/workspaces main` |

在工作区的窗口里，看到的是关于它的消息和在那里执行过的命令，每条命令带结果和输出的前几行。在这里说的话就是关于这个工作区的。在主对话里，这样的消息后面带着工作区的名称。

## 命令请求

Agent 请求执行命令时，会出现一个框，显示命令全文、谁请求的、在哪里执行。可以选 **Allow once**（允许这一次）、**Always allow**（以后都允许）、**Refuse**（拒绝）或 **Later**（以后再说）：按数字，或者用上下键移动后按 Enter；Esc 等于拒绝。**Later** 关掉这个框，请求继续等着。输入框里有字时不弹出。

`/approve` 允许正在等的那一条，只这一次；`/approve always` 以后都允许；`/deny` 拒绝。有几条在等时，先从列表里选一条。在这里答过的，在 app 里也就答过了，反过来也一样。`/requests` 列出等着的命令，以及工作目录和每个工作区里执行命令要不要先同意，在后者上按 Enter 可以改，也可以改谁的同意算数。从一项请求上选 **Always allow**，这一条也会执行。

## 批准

在会话里，有一步要等你决定时，对话在输入框上方提问：它要做什么、为什么要等你、有哪些回答。

```text
● Approval needed
  git push origin main
  It waits for you because it is a step of the kind "send" · A7 · cancelled in 30 min if nobody answers

  Do you want to proceed?
  ❯ 1. Allow once
    2. Allow for this session
    3. Deny
  Enter to answer · esc to decline · tab to add a note
```

用上下键移动后按 Enter，或者直接按数字。Esc 等于拒绝。Tab 打开一行补充说明，不管回答是哪个都会带上；再按 Tab 关闭。提问占用按键期间，你正在输入的内容会先放到一边，回答之后回来。`/approve` 和 `/deny` 用命令回答。哪些步骤要等你，见[权限](/docs/zh-cn/configure/permissions/)。

## 快捷键

| 快捷键 | 作用 |
|---|---|
| Enter | 发送 |
| Shift+Enter、Ctrl+J、Alt+Enter、`\` Enter | 换行 |
| 上、下（Ctrl+P、Ctrl+N） | 在草稿里移动；然后翻历史 |
| Ctrl+R | 搜索历史 |
| Tab | 接受补全；在会话的批准提示里，打开补充说明 |
| Esc | 停下这一回合；关闭列表或按键面板；在批准提示和命令请求里，拒绝 |
| Esc Esc | 清空输入（上键找回） |
| Ctrl+C | 停下这一回合；清空输入；按两次退出 |
| Ctrl+D | 删除光标后的字符；输入框为空时按两次退出 |
| Ctrl+L | 重画终端 |
| Ctrl+O | 详细记录 |
| Ctrl+T | 时间线（在会话里） |
| Shift+Tab | 执行命令要不要先同意；在会话里，批准的档位 |
| Alt+P | 换模型 |
| Ctrl+S | 暂存输入；输入框为空时取回（发送之后也会自动回来） |
| Ctrl+G、Ctrl+X Ctrl+E | 用你的编辑器编辑输入（`VISUAL`、`EDITOR`） |
| Alt+V（Windows）、Ctrl+V | 附上剪贴板里的图片 |
| Ctrl+Z | 挂起回到 shell（Windows 上没有） |
| Ctrl+A、Ctrl+E、Ctrl+K、Ctrl+U、Ctrl+W、Ctrl+Y、Alt+Y、Alt+B、Alt+F、Alt+D、Ctrl+_ | 行内编辑 |
| 空输入框里的 `?` | 按键面板 |

在 macOS 上，Alt 开头的快捷键需要打开“Use Option as Meta Key”（Terminal），或者把 Option 设成“Esc+”（iTerm2）。

占满整个终端的列表（`/model`、`/workspaces`、`/config`、`/sessions`、`/memory` 等）都用同一套键：上下（Ctrl+P、Ctrl+N）、PageUp、PageDown、Home、End，Enter 选中，Esc 关闭；在选择器里打字过滤，`?` 显示这一屏的键。

## 命令

| 命令 | 作用 |
|---|---|
| `/help` | 它是什么、快捷键和命令；在会话里还有技能 |
| `/workspaces [open NAME \| connect PLACE \| disconnect NAME \| main]`（`/workspace`） | 这个 agent 的工作区（[见上](#工作区)） |
| `/requests`（`/consent`） | 等你同意的命令，以及哪里已经允许（[见上](#命令请求)） |
| `/approve [always]`、`/deny`（`/reject`） | 回答正在等的请求（[见上](#命令请求)） |
| `/branch` | 从一条消息分支，最后一条排在最前：从你接下来说的话开始，原来的对话不变 |
| `/rename [name]` | 给打开的分支改名；主对话没有别的名字 |
| `/sessions` | 主对话和它的分支，以及已连接平台上的对话（在这里只读）；在会话里，正在运行的会话 |
| `/resume [conversation]`（`/continue`） | 指定的那个对话，或者从列表里选 |
| `/tree` | agent 的行为树 |
| `/blackboard` | 行为树据以判断的各项，现在的值 |
| `/memory [N]`（`/instructions`） | agent 记忆里的记录；在会话里是指令文件（`N`：打开对应的文件） |
| `/calendar` | agent 的日历 |
| `/channels`（`/platforms`） | agent 在聊天平台上的账号 |
| `/tasks [create TEXT \| claim ID]`、`/showcase`、`/feeds`、`/commons` | 任务、展示、订阅、这台电脑上的群 |
| `/agent`（`/ghost`、`/profile`） | 身份：切换、新建、改名、暂停、删除 |
| `/usage [week \| month \| limit DOLLARS \| fill]`（`/cost`、`/stats`） | 这个身份花了多少；它的 24 小时上限 |
| `/model [model]`（`/models`） | agent 用的模型：指定的那个，或者从列表里选；在选择器里也能编辑列表 |
| `/effort [level]` | 思考强度，选项是当前模型有的档位 |
| `/login`、`/logout` | 添加或移除一个模型来源：本机已登录的 agent、提供商的 key、本机模型 |
| `/status [stop]`（`/host`） | 版本、模型、身份、提供商和后台服务是否有应答；`stop` 停掉后台服务 |
| `/config [key=value ...]`（`/settings`） | 设置，或者直接设一项：`/config terminal.editor_mode=vim` |
| `/permissions`（`/allowed-tools`） | 任务的批准规则 |
| `/mcp`、`/acp`（`/external-agents`） | 任务使用的 MCP 服务和外部 agent：列出、添加、测试、删除 |
| `/skills` | 这台电脑上的技能；在会话里每个技能也是一条命令 `/名字` |
| `/packages`（`/plugin`） | 已安装的扩展包和包目录 |
| `/library` | 各个库；在会话里还有它记住的东西 |
| `/transcript` | 每一步的详细记录 |
| `/copy [N]` | 复制最近一条回复（倒数第 N 条）；有代码块时可以选其中一块 |
| `/export [file]` | 把对话导出成纯文本：写到文件，或者选择复制或保存 |
| `/keybindings`、`/terminal-setup` | 你的快捷键文件；让 Shift+Enter 在 VS Code、Cursor、Windsurf、Alacritty 或 Zed 里换行 |
| `/doctor`、`/update`、`/version` | 检查这次安装；有没有新版本；当前版本 |
| `/experiment` | 做一个实验任务的对话，需要 eval 包 |
| `/import` | 打开别的 agent 的记录，只读 |
| `/stop`（`/pause`、`/cancel`） | 停下正在做的事，和 Esc 一样 |
| `/exit`（`/quit`、`/detach`） | 退出；正在运行的继续 |

在会话里还有：

| 命令 | 作用 |
|---|---|
| `/clear`（`/reset`、`/new`） | 开一个新对话；当前对话继续 |
| `/mode [plan \| ask \| auto \| full]`、`/plan`、`/ask`、`/auto`、`/full` | 执行模式：查看，或者设成哪一种 |
| `/approve [app \| session \| always]`、`/deny [why]`（`/reject`） | 回答等你批准的那一步 |
| `/agents [on]` | 它的子 agent：打开、停掉其中一个；`on` 允许它启动子 agent |
| `/init [guidance]` | 扫描项目并创建或完善 `AGENTS.md` |
| `/diff`、`/merge` | 编程会话中未提交的改动；合并一个已关闭的会话的工作 |
| `/timeline` | 谁在什么时候做了什么 |
| `/learn [minutes] [topic]` | 一个熟悉环境的对话 |
| `/environment`、`/end` | 它在哪里工作；结束它 |
| `/steer`、`/terminal`、`/answer`、`/handoff` | 和别的 agent 的会话 |

身份只有一个主对话，所以在那里输入 `/clear`、`/reset`、`/new`，得到的回答是改用什么：`/branch` 从其中一条消息另开一个对话，`/workspaces` 打开一个工作区。不是命令的名字会得到 `Unknown command: /name`，有相近的命令时一并给出。

## 各个视图

下面每一个都占满整个终端，显示的数据和 app 的页面、命令行是同一份，用上面那套键操作；`?` 列出这一屏的键，没有内容的视图会直接说明。

| 视图 | 作用 |
|---|---|
| `/calendar` | agent 的日历：谁计划了什么、做过什么、结果怎样、什么时候暂停过。`d` `w` `m` 看一天、一周、一个月；`t` 回今天；`n`、`p` 下一段、上一段；`c` 新建；Enter 打开条目，`e` 编辑；`x` 或 Delete 删除，重复的条目整个删除，删之前会问；`z` 撤销；`/` 按标题和备注搜索。放在已经过去的时间上的条目标成 `◌ missed`：它从来没有到期过。 |
| `/tree` | 行为树的各个节点，带条件和它做什么；Enter 显示一个节点的全部。只读。 |
| `/blackboard` | 行为树据以判断的各项，带值和对象；最后一次处理所为的那几项有标记。`r` 重新读取。只读。 |
| `/memory` | 记忆里的记录，最近的在前；Enter 显示一条，`/` 搜索正文。只读。 |
| `/usage` | 这个身份花了多少：`t` 今天、`w` 最近 7 天、`m` 最近 30 天；`c` 按对话、`o` 按模型、`k` 按任务、`a` 全部。走你自己订阅的调用按次数算，不折成美元。`l` 改 24 小时上限，`f` 补满。 |
| `/channels`、`/mcp`、`/acp` | 一张列表分三组：渠道（按身份）、MCP 服务、外部 agent。`a` 往光标所在的组里添加，`t` 测试，`x` 删除，Enter 打开一行。断开过的可以从它那一行重新连接，只问没有保存的内容，比如密码。渠道来自渠道包：可选的类型、每一个问题和每一句话都是包声明的。一个都没装时，列表会说明渠道从哪里来。 |
| `/config`、`/permissions` | 每一项设置按它的名字列出，归在应用里它所在的那一页下面，值用文字表示；打字搜索；Enter 修改。少数人才需要的设置排在所在页面的最后，归在“Advanced”下面。属于身份的设置改的是正在打开的那个身份。 |
| `/model` | 已启用的模型，每个都带着它的来源和思考档位；**More models of …** 向来源要它提供的全部模型，保存你选的那个；**Add a source** 从这台电脑上已有的来源（已登录的 agent、key、本机模型）里添加一个：先用一次不保存任何东西的调用试一下，你确认之后才保存，选的是 agent 时接着问用它的哪个模型。 |
| `/agent` | 身份：Enter 把一个设为当前身份并在这里打开，`n` 新建，`r` 改名，`p` 暂停或继续，`x` 在说明会删掉什么之后删除。 |

## 自定义按键

`/keybindings` 打开数据目录（`~/.harness`）里的 `keybindings.json`，没有时先按默认值生成。格式和 Claude Code 的快捷键文件一样：一个 `bindings` 数组，每一块有 `context` 和一张“按键 → 动作”的表；值写 `null` 表示解绑。保存后立即生效，不用重启。

```json
{
  "bindings": [
    {
      "context": "Chat",
      "bindings": {
        "ctrl+k": "chat:newline",
        "ctrl+s": null,
        "ctrl+x ctrl+k": "command:calendar"
      }
    }
  ]
}
```

| 上下文 | 动作 |
|---|---|
| `Global` | `app:interrupt`（Ctrl+C）、`app:exit`（Ctrl+D）、`app:toggleTranscript`、`app:toggleTimeline`、`app:redraw` |
| `Chat` | `chat:submit`、`chat:newline`、`chat:cancel`、`chat:clearInput`、`chat:cycleMode`、`chat:modelPicker`、`chat:undo`、`chat:externalEditor`、`chat:stash`、`chat:imagePaste`、`history:search`、`history:previous`、`history:next`，以及对应任意命令的 `command:<name>` |
| `Autocomplete` | `autocomplete:accept`、`autocomplete:dismiss`、`autocomplete:previous`、`autocomplete:next` |
| `Confirmation` | `confirm:yes`、`confirm:no`、`confirm:previous`、`confirm:next`、`confirm:addNote` |
| `HistorySearch` | `historySearch:next`、`historySearch:accept`、`historySearch:cancel`、`historySearch:execute` |
| `Transcript` | `transcript:exit`、`transcript:toggleShowAll` |
| `Help` | `help:dismiss` |
| `Select` | `select:next`、`select:previous`、`select:pageUp`、`select:pageDown`、`select:first`、`select:last`、`select:accept`、`select:cancel` |

一个按键是用 `+` 连起来的修饰键（`ctrl`、`shift`、`alt` 或 `meta`、`cmd`）加一个键：一个字符，或者 `escape`、`enter`、`tab`、`space`、`up`、`down`、`left`、`right`、`pageup`、`pagedown`、`home`、`end`、`backspace`、`delete`、`f1` 到 `f12`。组合键是用空格隔开的几个按键。Ctrl+C 和 Ctrl+D 不能改绑；Ctrl+M、Ctrl+I、Ctrl+[、Ctrl+H 也不能，终端把它们当作 Enter、Tab、Escape、Backspace 发送。文件里的错误（读不出来的 JSON、拼错的修饰键、不存在的上下文或动作）会在对话里说明；能读出来的绑定照常生效。

想在输入框里用 Vim 的键，在 `/config` 里把 `terminal.editor_mode` 设成 `vim`：Esc 进入 NORMAL 模式，Enter 仍然发送。

## 终端

Shift+Enter 能不能到达对话取决于终端。Ctrl+J 和 `\` 加 Enter 始终可用。

| 终端 | Shift+Enter |
|---|---|
| Windows Terminal、Windows 控制台 | 可用 |
| iTerm2、WezTerm、Ghostty、Kitty、Warp、foot、Alacritty 0.16 及以后、xterm | 可用：对话启动时请终端上报带修饰键的按键，结束时恢复原状 |
| VS Code、Cursor、Windsurf、Zed、0.16 之前的 Alacritty | 运行一次 `/terminal-setup`：它往终端自己的配置里加一条 Shift+Enter 绑定（先备份文件；已有的绑定保持原样） |
| tmux | 在上面几行的终端里，往 `~/.tmux.conf` 加上 `set -s extended-keys on` 和 `set -as terminal-features 'xterm*:extkeys'` |
| GNOME Terminal、Apple Terminal、JetBrains IDE | 不可用：用 Ctrl+J、`\` 加 Enter，或者在 Apple Terminal 里打开“Use Option as Meta Key”后用 Option+Enter |

## 让它继续运行

**后台服务**在 `/exit`、关闭终端或 SSH 断开之后继续运行对话。重新打开 `the-harness` 就接着用。`/status` 显示后台进程；`/status stop` 停掉它和其中的对话。

`the-harness --continue` 打开主对话，`the-harness --resume ID` 打开另一个对话或一个会话。已结束的会话带着它的消息和事实在新的内核里恢复（[会话](/docs/zh-cn/use/sessions/)）。只跑一个脚本任务时用 `the-harness run "task"`（[CLI](/docs/zh-cn/use/cli/)）。

会话在打开时会问在哪里工作：不带环境、一个项目目录、后台浏览器或应用、桌面，或者单独的显示器。Enter 确认高亮的选项；`/environment` 为下一个对话选择，`/config` 里的 `session.environment` 可以让它不再问，`--workspace KIND` 只对这一次生效（[CLI 工作区](/docs/zh-cn/use/cli/)）。
