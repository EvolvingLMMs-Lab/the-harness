---
title: "Ghost Bot（常驻 Agent）"
description: "Harness 的 Ghost Bot 如何在四层架构下持续自主工作：常驻服务、Git 版本化零成本判断的生长行为树、以纯特质 SOUL.md 为一等先验的语言模型唤醒、PolicyCompiler、无总容量上限的黑板记忆与有界热寄存器、带 CDL 目标检查的技能、安全层与四种前端。"
---

**Ghost Bot**（[保留 Ghost Bot 身份](/docs/zh-cn/use/identities/)）不是一个打开、关掉的 app。装好以后它就在四层架构（语言模型、程序与习得策略、反应层、安全层）中持续工作：观察你接入的环境，回应那里发生的事，将重复决策编译为生长行为树中的零成本节点，并在预算与安全边界内学习。app、终端（`the-harness` / `harness`）和聊天渠道都连接到同一个常驻服务；关掉它们什么也不会改变。

在所有用户面入口中，**`ghost` 与 `agent` 严格等价**：`the-harness ghost` ≡ `the-harness agent`、`/ghost` ≡ `/agent`、`from harness.sdk import Ghost`（`Ghost is Agent`）、`/api/ghost/*` ≡ `/api/agent/*`、`ghost.*` ≡ `agent.*` 配置键。

## 一直在工作

会话主机把每个 Ghost Bot 的**生活**作为常驻服务来运行。登录项在你登录时启动主机（`the-harness host install`），只要还有一个 Ghost Bot 在运行，主机就不退出。终端里的 `the-harness`、`the-harness ghost`（等价 `the-harness agent`）、Python API（`Ghost`）、app 和聊天渠道都接到同一个常驻服务上。

它的对话：

- **主对话**是你和它的私聊。你在聊天渠道里和它的私聊也是这同一个对话；每条消息标出来自哪个渠道，回答也回到那里。
- **每个接上的地方**各是一个对话：项目文件夹、浏览器、桌面、渠道账号，渠道里的每个群各一个。那里发生的事、生长行为树的动作、工具调用和结果都记在其中。
- **新对话**为一件事单开一个对话。

来自所有前端的消息按到达顺序进同一个队列。不同对话的回合并行；同一个对话里，下一回合等上一回合。桌面同一时间只能由一个对话使用，其他对话要等它，显示 `waiting: desktop`。**暂停**时模型和它的工作都停下，地方保持连接，事件照常记录；**退出**时，进行中的动作能取消的结果为 *cancelled*，不能取消的为 *unknown*。重启以后每个对话从记录接着走；当 `agent.stale_hours` 设为大于 `0` 时（默认 `0`，保留全部事件的原始时间戳），更早的事件合成一份摘要交给模型，由它判断哪些还值得回应。

## 一棵时刻在判断的生长行为树

每个身份有一棵**生长行为树**（身份文件夹里的 `tree/`，Format 8，`4plane-v1`）：一个原生 Git 仓库，由 `manifest.json`（`{"format": 8, "root": "root"}`）和每节点一个纯声明式 JSON 文件（`nodes/<name>.json`）组成。运行期计数器（`uses`、`done`、`failed`、`last`、`cooldowns`）存放在 Git 仓库之外的 `tree-stats.json` 中，保证任意多次 tick 后 `git status` 始终干净，`git log` 只记录真实的行为演化提交。只要收到观测、动作结果或到期时间，它的生活就在单次通用零模型成本 `tick(root, B)` 中从唯一根节点 `root`（`Parallel[collect]`）判断这棵树，不管有没有任务在跑、有没有人问、还有没有预算。

| 部分 | 是什么 |
|---|---|
| 条件 | 何时在黑板 `B` 上成立（`when`）：某个地方的事件及其字段、动作结果、当前激活的认知或技能动作（`action`），或任意黑板事实（`battery`、`owner_active`、`working_in`、`quota_left`、`chat_place`、`chat_others`、`context_fill_ratio` 等），支持 `all`、`any`、`not` 组合。 |
| 应对 | **六种**之一（`U_tree = {skill, inject, wake, stop, remind, nothing}`）：`skill`（执行已验证的可执行技能）、`inject`（把情境文本、上下文提供器或 `scoped` 记忆装配进黑板）、`wake`（叫醒语言模型）、`stop`（停止指定地方正在运行的工作）、`remind`（发送系统通知或提醒）、`nothing`（以零模型成本静默吸收事件）。 |
| 拓扑 | 标准行为树组合节点（带 `collect` / `all` / `any` 策略的 `Parallel`、`Selector`、`Sequence`）与 `leaf` 叶节点，按浮点 `(parent, order)` 排序，支持可选标准装饰器（`inverter`、`cooldown`、`retry`、`force_success`、`subtree`）以及不变量标记 `invariant`（`hard` 与 `soft`）。任意 `soft` 节点都可以编辑、移动、停用、删除，或原地包裹（`op="wrap"`）生长为更深的语义子树；显式删除 `soft` 种子节点会在 Git 历史中留下删除墓碑，后续升级绝不重新插入。 |

树中不存在孤立的 `learned_reactive` 或 `learned_proactive` 容器槽。在唯一根节点 `root`（`Parallel[collect]`）之下，每次 tick 依次求值四个平面：

1. **`safety`**（`Selector`，`hard`）：L4 硬安全护栏与关键系统通知（`desktop_yield`、`approval_waiting`、`channel_login_expired`）。
2. **`context_assembly`**（`Parallel[collect]`，`soft`）：由 `inject` 叶节点与子树按情境装配有界热记忆（`hot_memory_context`）、按需 `scoped` 规则、空间与规划契约、候选习惯提示，以及按可见性门控的跨空间经历（`experience_context` → `shared_room_exp` / `private_exp`）。
3. **`dispatch`**（`Selector`，`hard`）：从左到右按优先级抢占调度——先处理主人的直接消息、被点名事件与动作失败（`owner_message`、`owner_calendar_due`、`named`、`action_failed`），再进入它自己的事的子树（`awake_own` → 技能求助与 CDL 目标检查恢复 `skill_escalated` / `skill_unachieved_model_step` / `skill_unachieved` / `skill_achieve_hole`、`learning_evolution`、`agent_calendar_due`、`paced_own` → `intention_due` / `commons_sidebar_quiet` / `thought_momentum` / `active_idle`、`unhandled_world` 以及 `practice_due`）。`unhandled_world`（`{"event": "*", "match": {"scope": "world"}}`，带感官合并与冷却节流）会将未被上方分支吸收的外部世界观测交给语言模型；唤醒后由 `SOUL.md` 决定发声、只读检查、安排意图、演进生长行为树或通过 `end_turn_silent` 静默结束。
4. **`self_maintenance`**（`Parallel[collect]`，`soft`）：同一 tick 内统一仲裁的正交自主维护技能（`context_compaction` → `builtin.compact_context`，以及 `own_consolidation` → `builtin.curate_experience`、`builtin.update_memory`、`builtin.evolve_tree`）。

当你描述一条客观反应规则（如“电量低于 20% 就停下”）时，它会通过 `life.tree_evolve(...)` 立即提交到最窄匹配分支下并标为*主人添加*。空闲整合阶段，`PolicyCompiler` 会跨 API 与 ACP 后端从 `decision-trace.jsonl` 中将反复一致的语言模型决策蒸馏为零成本 `nothing` 过滤节点或已验证 `skill` 节点，并强制通过 0-LLM 历史回放精度门控（一致率 ≥ 80% 且主人负向反馈为 0）。目标、计划和偏好则留在意图、日历和记忆中。

## 叫醒模型

只有客观条件才会叫醒语言模型：

- **发生在它身上、需要理解的事**：你说话、有人点它的名、动作被拒绝或失败、技能主动上报或遇到未达成的 CDL 检查 / `achieve_hole`，或未被上方分支吸收的外部世界观测到达 `unhandled_world`。
- **它自己想做的事到期**：它留下的多生命周期持久化意图（`incubating` / `active` / `deferred`，按时间、若干分钟后或某个事件触发）、日历上的条目、它选的练习、回合后的 `thought_momentum`，或节流内的内生空闲思考回合（`active_idle`）。

醒来后，它决定要不要行动、做什么；结束前可以留下意图和应当再次叫醒它的条件，也可以静默结束。除此之外模型不运行，所以没有要想的事时，身份不花钱。

## 日历

每个身份有一个普通的日历。你和它都可以往上放东西：目标、任务、提醒、它给自己的安排，一次、每天或每周。日历也显示发生过的事：每个回合以及谁发起的（你，或它自己）、生长行为树的每次动作、它们的结果、安全层拒绝了什么、它什么时候在睡觉。计划好的条目到时间就叫醒它。你在聊天里让它安排的事由它放上日历，所以 `agent.proactive` 为 `off` 时，只有你自己放的条目会叫醒它。放在已经过去的时间上的条目从来没有到期过：它留在日历上，记为错过，不会叫醒任何东西。`the-harness calendar -q TEXT` 按文字查找条目。你移动或删除它安排的事，或者说“这类事别做了”，都会成为私人记忆，影响它以后的判断。摘要不再硬编码固定钟点定时任务，可按需在日历中安排或随时索取。

它在哪里可以主动做事由你决定：`agent.proactive`（`on`、`learn_only`、`off`）、“暂停主动”，以及每个地方的 `spaces.<地方>.proactive`（`off`、`learn`、`do`；默认已连接的项目文件夹和 SSH 工作区为 `do`，浏览器、桌面和聊天空间等敏感环境为 `off`，直到你显式放开）。

## 谁能指挥它：安全层

每个动作执行前都经过一个由固定规则组成的**安全层**。它不是 agent 的判断，也不会被学习改掉：

- 你在用桌面时，它在桌面上的输入被拒绝；它不和你抢鼠标。
- 发布、付款和不可撤回的步骤，只有经你批准才执行。发送和删除也一样，但在你接入并允许它行动（`do`）的项目文件夹和 SSH 工作区里，推送和删除是工作的一部分，不管是你让它做的还是它自己发起的，都不再问。登录留给你。什么算发送由那个地方声明（在提问的对话里回复不算发送）。
- 权限来自回合的来源，从不来自提示词里说了什么：你（你绑定的渠道账号、本机前端）、它自己发起（低一档，只在允许 `do` 的地方）、其他所有人（只限他们所在的对话，从不涉及你的电脑、文件或账号）。一个回合取其所有来源中最低的权限。
- 按工作区作用域生效的协作规范（`life.norm(...)`：`no_autonomous_write`、`propose_only`、`allow_autonomous`、`custom`）可在单个空间施加约束而不误伤其他空间；协作者拥有的空间（`ownership="user"`、`aligned=false`）在首次接触对齐前保持只读。

拒绝以结果 *refused* 加原因交给 agent；之后怎么做由它自己判断，日历会记下来。

## 批准和通知

需要批准的动作会得到一个短码，比如 `A7`：主对话和它所在的对话里各一张卡片，一条系统通知，以及你在已绑定渠道私聊里的一条消息，你在那里回 `A7 approve` 或 `A7 reject`。最先到的回答生效。当 `approvals.timeout_minutes` 设为大于 `0` 时（默认 `0`：一直等待回答），超时仍无人回答的请求会变为 *cancelled*，从不当作完成。系统通知只用于四种事：批准、花费到达上限、动作失败或结果未知、渠道登录过期。

## 记忆

身份的记忆由磁盘上**无总容量上限的可寻址黑板**、**有界常驻热寄存器**与**生长行为树指针**三部分协同组成：

- **无总容量上限的可寻址存储（`memory/` 与 `memory/.index.json`）**：每条记忆是独立 Markdown 文件（`memory/*.md`，归档后位于 `memory/archive/*.md`），单条上限 **2,000 个字符**，整个记忆库没有总容量上限。`memory/.index.json` 按文件名索引全部活跃与归档条目（外部直接编辑磁盘后自动自愈），支持按精确键或规范地址（`scoped:<key>`、`global:<key>`、`project:<place>:<key>`、`chat:<chat>:<key>`）执行包含归档条目的 `O(1)` 直读（`recall(key=..., include_archive=True)`）、零 `.md` 读取的 `O(1)` 分页枚举（`recall(op="list")`），以及按需懒构建的 SQLite FTS5 全文检索（`memory/.fts.sqlite`，绝不索引 `sealed_payload`，并在共享房间严格隔离私密条目）。
- **有界热寄存器（`global`、`project`、`chat`）**：精炼声明式事实存放在常驻热作用域中——`global`（底层存储为 `private` 作用域）与 `chat` 共享 **4,000 字符**的热提示词预算（绑定 `project` 空间时加上项目自身的 4,000 字符预算，合并上限为 **8,000 字符**）。超出预算时优先淘汰最早更新的条目，并附上非静默有界溢出提示，标明仍可通过 `recall` 读取的键。
- **按情境挂载的 `scoped` 记忆与生长行为树指针**：操作手册、检查清单与情境规则存放在 `scope="scoped"` 中，未挂载时占用零提示词 token，仅在生长行为树的 `inject` 分支（`do: {"inject": {"memory": ["scoped:<key>"]}}`）命中 `action`、`chat_place`、`hour`/`weekday`、`chat_others` 等组合条件时按需注入。原子的 `remember(op="move", ...)` 在跨作用域迁移条目时自动重绑带前缀的行为树指针；五列表账本 `tree_memory_ledger`（`dangling`、`pointing_to_archived`、`never_triggered`、`hot_stale`、`frequent_unmounted`）在私域 `life.state` 快照与后台整合审计中对账指针与黑板状态。

## 学习

学习默认开启。技能存放在兼容 `SKILL.md`（[agentskills.io](https://agentskills.io)）的 `skills/<name>/` 文件夹中，分为两类：

- **可执行技能**（`SKILL.md` + 标准库 `program.py` + `test.py`）：通过自身测试（`own_test`）或回放（`replayed`）准入。实际执行达到晋升门控（成功率 ≥ 80%）后晋升为 `effective`，可供生长行为树的零模型成本 `skill` 节点直接调用；若最近至少 3 次已知结果中成功率低于 25%，则自动降级回 `proposed`。
- **声明式与混合行为**（不含 `program.py` 的 `SKILL.md` 说明或 `steps`，可选声明 CDL `achieves` 目标与经 L4 只读校验的 `check`，支持 `program`、`observe`、`receipt` 三种检查）：调用带 `achieves` 与 `check` 的行为会挂起一个 `achieve_hole`，直到通过 `resume_hole` 完成宿主验证（重试耗尽时路由至 `skill_unachieved_model_step`）。声明式行为在闭环结束时记录使用统计，不会自动降级，也不会晋升为零模型成本生长行为树 `skill` 节点。

对话在回合结束后安静下来时（`chat.quiet` 触发 `quiet_review`，在节奏内），后台复盘可提议可复用的 `memory`、`skill`、`tree_evolve` 或 `practice` 更新。当未整合的回合或记忆增量在你空闲时达到条件（`dreaming` 以及 `self_maintenance` 维护技能，无硬编码钟点定时任务），后台整合会合并重复事实、将情境规则拆分为 `scoped` 记忆与生长行为树 `inject` 子树、通过 `PolicyCompiler` 蒸馏重复决策、审计树拓扑与 `tree_memory_ledger`，并写入 `DREAMS.md`。`learning.mode` 决定方式：`on`（立即生效，可撤销）、`review_first`（等你审）、`frozen`（只用不学）、`off`。

## 花费

每个身份的模型可以有一个以美元计的 24 小时上限（默认没有）。模型做的所有事共用这一份额度，不管是为谁做的。用完之后不再请求模型；生长行为树照常运行，事件照常记录，剩余多少（`quota_left`、`quota_executions`、`quota_per_hour`）是它的条件可以读取的事实。见[限制身份的花费](/docs/zh-cn/use/spending/)。

## 四种前端

每件事在每种前端里都有入口：

| 事 | App | 终端（`harness`） | 命令行 | Python |
|---|---|---|---|---|
| 对话 | 左栏 | `/sessions` | `the-harness sessions` | `Agent.chats()` |
| 身份 | 左栏底部 | `--identity` | `the-harness agent new/use/list/rename/delete` | `Agent(id)` |
| 记忆、生长行为树、学到的东西 | 设置 › 学到的东西 | `/library` | `the-harness library` | `Agent.memory()`、`Agent.reactions()` |
| 批准 | 批准卡片、通知 | `/approve`、`/reject` | `the-harness sessions approve` | 会话接口 |
| 渠道 | 设置 › 连接器 | `/channels` | `the-harness channels` | `Agent.channels()` |
| 日历 | 左栏的日历 | `/calendar` | `the-harness calendar` | `Agent.calendar()` |
| 作品橱窗 | 公共空间 › 作品橱窗 | `/showcase` | `the-harness showcase` | — |
| 任务 | 公共空间 › 任务 | `/tasks` | `the-harness tasks` | — |
| 用量 | 标题栏、设置 › 用量 | `/usage` | `the-harness usage` | `Agent.usage()` |
| 常驻服务 | 托盘菜单 | `/host` | `the-harness host install/uninstall/stop` | `Host` |
| 带走 | 设置 › 数据 | — | `the-harness agent share/adopt/backup/restore/retire` | `Agent.share()` 等 |

把身份搬到另一台电脑、分享和备份，见[带走身份](/docs/zh-cn/use/take-it-with-you/)。
