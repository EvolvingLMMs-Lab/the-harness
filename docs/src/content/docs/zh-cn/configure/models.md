---
title: "模型和 provider"
description: "接入任意 provider 的托管模型，或你自己运行的模型，并选择由哪个模型做什么。"
---

对话可以用模型，也可以用 agent，有一种就够：provider 的 API key、本机上运行的模型，或者这台电脑上已登录的 agent（Claude Code、Codex、Gemini CLI、Grok 等），由它[自己干活](#自己干活的-agent)。

各处都把三样东西分开：**来源**（谁的账号）、**模型**（这个来源提供的某一个）、**思考强度**（这个模型自己有的档位）。选一个来源时保存的是它的某个模型，用模型自己的名字：agent 来源保存的是它自己当前设的那个。来源的其它模型都只差一步（app 的模型选择器和 设置 › 模型 里的 **某来源的其它模型…**，终端聊天里的 `/model`），agent 的模型就是它通过 ACP 声明的那些。思考强度的选项是当前模型有的档位，所以会跟着模型变；模型没有档位时就不显示。agent 自己声明各模型的档位；网关的目录（OpenRouter）给出每个模型的档位；直连提供商时用它的 API 能区分的那几档（OpenAI、Gemini：低、中、高；Anthropic、Qwen：不思考、低、中、高；DeepSeek：不思考、低、高、最高；xAI：低、高）。

## 已保存的模型

终端中的 `/models` 打开模型清单，`/model` 选择模型。

直接编辑 `~/.harness/models.json`。设置了 `HARNESS_DATA` 时，文件在该目录下。

```json
[
  { "provider": "ollama", "model": "my-model", "name": "本地模型", "enabled": true }
]
```

自定义端点可填 `base_url`，支持推理档位时可在 `efforts` 中列出该模型的档位 ID。
未选择档位时使用服务商默认值。密钥仍通过服务商设置或环境变量管理。

OpenRouter 会报告每次调用花了多少钱。其他 provider 可在条目上写 `"prices": {"input": 0.27, "output": 1.1}`（每百万 token 的美元价格），agent 身份的 24 小时上限就按它计算这个模型的调用；没有价格时，这些调用计入每日调用次数上限（[限制身份的花费](/docs/zh-cn/use/spending/)）。

## 设置和更换模型

第一次运行 `the-harness`（以及 app）时，它会列出这台电脑上已有的：已登录的 agent、环境变量或凭据里的密钥、本机模型，以及手动添加一个 provider。选了模型会让它回答一个词，选了 agent 会连接它，成功才保存。`the-harness setup` 重新走一遍首次引导，`the-harness model` 只换模型，`the-harness model --list` 以 JSON 打印发现的来源。provider 和它的密钥保存在 `~/.harness/config.toml` 中：

```toml
[model]
provider = "openrouter"
model = "deepseek/deepseek-v4.1-flash"
reasoning_effort = "low"           # optional: low, medium, high
# base_url = "https://..."         # another address for the provider, such as a proxy

[keys]
OPENROUTER_API_KEY = "sk-or-..."
```

可以在 app 的 **设置 › 模型与代理** 里选择默认模型并检查密钥。如果直接编辑 `[model]`，其 provider、model 和 endpoint 必须与 `models.json` 中已启用的条目一致；不一致时会显示两个文件路径，不再静默改用另一个模型。请同时更新条目，或用 `--model` 明确选择已启用的模型。没有 `[model]` 时使用第一个已启用条目；明确保存空清单表示禁用全部模型，可以用 `/models` 添加条目。环境变量中的密钥优先于
`[keys]`。`[model]` 还接受 `max_output_tokens` 和 `checker`（同一 provider 的另一个模型，用来检查结果）
（[设置参考](/docs/zh-cn/reference/settings/)）。

## Provider

| Provider | 密钥变量 | 地址 |
|---|---|---|
| OpenRouter | `OPENROUTER_API_KEY` | 一个密钥用于大多数模型（默认） |
| OpenAI | `OPENAI_API_KEY` | `https://api.openai.com/v1` |
| Anthropic | `ANTHROPIC_API_KEY` | `https://api.anthropic.com/v1` |
| Google Gemini | `GEMINI_API_KEY` | `https://generativelanguage.googleapis.com/v1beta/openai` |
| xAI | `XAI_API_KEY` | `https://api.x.ai/v1` |
| DeepSeek | `DEEPSEEK_API_KEY` | `https://api.deepseek.com/v1` |
| Qwen (DashScope) | `DASHSCOPE_API_KEY` | `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| Zhipu GLM | `ZHIPU_API_KEY` | `https://open.bigmodel.cn/api/paas/v4` |
| Moonshot Kimi | `MOONSHOT_API_KEY` | `https://api.moonshot.cn/v1` |
| Ollama | 无 | `http://localhost:11434/v1` |
| Custom | `HARNESS_LLM_API_KEY` | 任何兼容 OpenAI 的服务器：vLLM、SGLang、LM Studio、网关 |

每个 provider 的步骤都相同：

1. **获取密钥**：在 provider 的控制台中获取。
2. **交给 The Harness**：在第一次运行 `the-harness` 时、在 `[keys]` 中、在 app 中，或作为 shell 中的变量
   （`export OPENROUTER_API_KEY=...`）。
3. **指定模型**：在 `[model]` 中，或在 benchmark 运行使用的模型文件中（见下文）。

## 模型文件

benchmark 的运行，以及任何需要为每个角色使用不同模型的运行，从**模型文件**读取模型，模型文件为 agent 的每个角色指定一个模型：

| 角色 | 作用 |
|---|---|
| `main` | 写 agent 的回复和程序 |
| `vlm` | 回答程序提出的关于图像的问题 |
| `pointer` | 在图像中指出目标 |
| `verifier` | 在 agent 结束前检查结果 |

只有 `main` 是必需的；`verifier` 沿用 `main` 的设置，再叠加它自己的设置。一个你自己的模型文件：

```toml
# my-model.toml
description = "Claude through Anthropic's API"

[main]
backend = "openai_chat"                    # any OpenAI-compatible endpoint
base_url = "https://api.anthropic.com/v1"
api_key_env = "ANTHROPIC_API_KEY"          # the variable that holds the key
model = "claude-sonnet-5-5"
reasoning_effort = "medium"
max_output_tokens = 8192
```

```bash
the-harness run experiment my-experiment.toml --model my-model.toml
```

`backend = "openrouter"`（默认）使用 OpenRouter，此时 `model` 是 OpenRouter 的 id，例如
`deepseek/deepseek-v4.1-flash`。一个角色的键：

| 键 | |
|---|---|
| `backend` | `openrouter`（默认）或 `openai_chat` |
| `model` | provider 的模型 id |
| `base_url`、`base_url_env` | 端点，或保存端点的变量 |
| `api_key_env` | 保存密钥的变量（默认 `OPENROUTER_API_KEY`） |
| `reasoning_effort` | `low`、`medium` 或 `high`，模型支持时有效 |
| `max_output_tokens`、`temperature` | 常见的采样限制 |
| `stream` | 流式返回回复；时间轴随之实时显示文本 |
| `timeout_seconds`、`retries`、`retry_seconds` | 等待多久，以及重试几次 |
| `extra_body` | 添加到每个请求中的字段，用于 provider 特有的选项 |
| `service` | 由 The Harness 自己运行的模型（见下文），代替托管模型 |

密钥只从环境变量读取，从不从文件读取。base URL 也可以来自环境变量（`base_url_env`），这样同一份配置可以指向另一台服务器，而不改变它的
identity。

## 在你自己电脑上的模型

**使用你自己运行的服务器**，例如 Ollama、vLLM、SGLang 或 LM Studio：在第一次运行时选择 **Ollama** 或
**Custom**（或在 `[model]` 中设置 `provider` 和 `base_url`），或者写一个模型文件，设置 `backend = "openai_chat"` 和它的 `base_url`：

```toml
[main]
backend = "openai_chat"
base_url = "http://localhost:11434/v1"
model = "qwen3-vl:32b"
api_key_env = "HARNESS_LLM_API_KEY"   # any value; the server ignores it
```

**或者让 The Harness 来运行它**：`local-models` 包提供模型服务，它们会自己安装环境和权重，并在运行需要时在 GPU 上启动。
角色可以指定这样一个服务，而不是托管模型：

```toml
[main]
service = "qwen3-vl-32b"
max_output_tokens = 2048
```

[服务](/docs/zh-cn/configure/services/)介绍了服务如何启动和停止。

## 自己干活的 agent

Claude Code、Codex 和其他支持 Agent Client Protocol（ACP）的 agent，可以在选模型的地方选。选了以后由它自己干活，提示词、工具、登录和模型调用都是它自己的。The Harness 启动你已登录的那个 agent，把你的消息发给它，并显示它做了什么；从不读取或保存它的登录信息，也从不把它当模型调用。

agent 缺的是对话所在的环境，所以环境会作为工具交给它：后台浏览器、这台电脑的桌面、另一台机器上的项目（SSH），或一个空间。这些工具的每一步都经过和其他 agent 相同的[权限检查](/docs/zh-cn/configure/permissions/)。在项目文件夹里，它用自己的工具。

边想边执行的程序、反应规则、学习库和预算属于 The Harness 自己的 agent。要用到它们的任务（`--library`、`--learn`、预算）需要带 API key 的模型或本机模型。

首次引导、`the-harness model` 和 **设置 › 模型与代理** 固定列出 Claude Code、Codex、Antigravity CLI 和 Grok，各带一个状态；同一个列表里的 **More agents…** 列出 ACP Registry 里其余所有 agent，Gemini CLI 也在其中。选中一个 agent 后会自动装好连接它所需的东西（`external-agents` 扩展包，桌面 app 自带；以及 ACP Registry 里这个 agent 的适配器）。Grok 和 Registry 里的 agent 不需要先在这台电脑上装它们的命令行：适配器就是 agent 本身，没登录时用它自己提供的方式登录（`the-harness agents login 名字` 列出这些方式；app 和终端会在它说“没登录”的地方直接给出）。Claude Code、Codex 和 Antigravity CLI 走它们自己的命令行和登录（`claude`、`codex`、`agy`）。它的调用按标价计入身份的 24 小时上限。

Registry 里的 agent 也可以在命令行里添加：

```sh
the-harness install external-agents
the-harness agents update
the-harness agents list --registry
the-harness agents add ACP_REGISTRY_ID
the-harness agents test ACP_REGISTRY_ID
```

在 `~/.harness/models.json` 里加一个条目。`model` 和 `efforts` 填这个 agent 在模型和推理档位选项里提供的值：

```json
[
  { "provider": "acp:ACP_REGISTRY_ID", "model": "MODEL", "name": "我的 agent", "enabled": true,
    "efforts": ["low", "high"] }
]
```

```sh
the-harness run "按日期重命名照片" --folder ./photos --model MODEL
```

`the-harness run --continue "下一条消息"` 会接着 agent 自己的会话往下做。

agent 上报的费用是按标价折算的金额，不是实际扣费：花费账户把这一轮计入当天的调用次数，把上报的金额记在旁边。

`--agent acp:ACP_REGISTRY_ID` 按名字启动同样的会话，在一个目录里工作（[外部 coding 会话](/docs/zh-cn/use/sessions/#外部-coding-会话)）。

## 不能读图的模型

模型不一定要能读图。每一轮都是文本，只有 agent 去看的时候才会发图（[观测与画面](/docs/zh-cn/reference/observations/#模型需要时才看)）。模型列表记录每个模型能否读图：**查找模型**会在 provider 的目录给出时采用目录的说法，你也可以在**模型详情 → 能读图**里修改，或在 `~/.harness/models.json` 的条目上写 `"images": false`。没有这个标记的模型视为能读图。

不能读图的模型不会收到图：

- 在项目文件夹里或不用环境时，它和其他模型一样工作。
- 在有屏幕的环境里，它依靠状态、元素和页面文本工作。它去看的时候，由 `model.vision` 指定的视觉模型（同一 provider 的另一个模型）用文字描述画面；没有指定时，它会被告知画面没有发送。
- 选择对话在哪里工作时，有屏幕的环境旁边会事先注明这一点。

## 选择模型

- 按任务选模型。终端里、文件上或窗口元素上的工作是文本；游戏、画布或摄像头场景要靠图像了解，需要能读图的模型，或者在旁边配一个视觉模型（见下）。
- 推理强度低的快速模型能让 agent 保持响应及时；每当有新情况发生，它都会再次询问模型，所以许多短调用好过少数长调用。
- `[limits]` 用模型调用次数和分钟数限制一个对话。身份以美元计的 24 小时上限按标价限制它的模型用掉多少（[花费](/docs/zh-cn/use/spending/)）。
- 子 agent 可以使用同一 provider 的另一个模型，作为更便宜或更强的帮手（[子 agent](/docs/zh-cn/use/sessions/#子-agent)）。
