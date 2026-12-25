---
title: "限制身份的花费"
description: "给一个 agent 身份的模型设 24 小时上限，查看还剩多少，以及这个身份花了多少。"
---

agent 身份每次思考都要用模型：在对话里、在它启动的任务里、在程序向模型提问时。每个身份可以有一个以美元计的 **24 小时上限**（默认没有）。发给它的模型的每一次请求，包括走你自己订阅的 agent，发出之前都按这同一个上限检查，不管是为谁发的。

## 上限怎样起作用

- 任意 24 小时里，模型大约用掉上限这么多，但不会一次用完：手里最多有上限的三分之一，用掉的匀速恢复，不是到半夜才恢复。
- 用完之后不再请求模型，正在进行的回答也会停下。恢复一点之后就能再开始；这时**剩余**会显示时间，如 `0% · 14:20`。
- provider 因为它自己的上限而拒绝时，一段时间内也不再请求它：**服务商**显示 `已达上限`，provider 说了时间就带上时间。

用掉多少按标价算：

- provider 报告的费用（OpenRouter 会报告）；
- 否则用模型清单条目里的价格（`"prices": {"input": 0.27, "output": 1.1}`，每百万 token 的美元价格，见[模型和 provider](/docs/zh-cn/configure/models/)）；你电脑上或本地网络里的模型在这里按一个很低的价格算；
- 否则按 token 估算；连 token 也不报告的，按时间估算。

所以对不按次收费的订阅，这个上限同样有效。你实际付了多少另外统计，见下文。

## 用完时

- 对话的这一轮以“模型的额度已用完”结束；正在运行的程序和反应继续运行，进来的事留到下一轮；
- `the-harness agent say` 返回同样的说明，退出码为 3。

## 修改上限

```sh
the-harness usage --limit 10 --identity work
the-harness usage --limit none
the-harness usage --fill
```

`--fill` 让额度马上回到满。在 app 里是**额度与自主**，在终端对话里是 `/usage limit 10`、`/usage limit none` 和 `/usage fill`。上限可以是 1 到 1000 美元，修改立刻生效。

早先版本里设的每日额度，会在这个身份第一次启动时变成 24 小时上限。没有价格的调用的每日次数、给你预留的那一份、只提高今天的额度，都没有了。

## 查看花费

```sh
the-harness usage
the-harness usage --range week --identity work
the-harness usage --range month
the-harness usage --from 2026-11-01 --to 2026-11-15 --json
```

显示上限和剩余、今天的花费、有价格和没有价格的调用次数，以及每个花了钱的对话和任务。`--range week` 和 `--range month` 覆盖最近 7 天和 30 天（`--from`、`--to` 指定任意日期）：总花费、按种类分的调用次数（有价格的；走你自己订阅的，附带按标价折算的金额，不收费；没有价格的）、这段时间里的每一天，以及按对话、按任务的拆分。在终端对话里，`/usage` 显示同样的内容，状态行显示身份和它今天的花费，例如 `工作 (work) · today $0.46`。

OpenRouter 也可以给 key 本身设一个每日重置的上限，对所有使用这个 key 的东西生效。

## 在 Python 里

```python
from harness.sdk import Agent

work = Agent("work")
week = work.usage("week")          # "today", "week", "month", or start= and end= days
print(week["cost_usd"], week["calls"], [day["cost_usd"] for day in week["days"]])
print(week["by_chat"], week["by_task"], week["quota"]["left"])
work.quota(limit=10)               # limit=None: no limit
work.quota(fill=True)
```
