---
title: "Limit what an identity spends"
description: "Give an agent identity's model a 24-hour limit, see what is left of it, and see what the identity spent."
---

An agent identity uses a model every time it thinks: in a conversation, in a task it starts,
when a program asks the model something. Each identity can have a **24-hour limit** in US dollars
(none by default). Every request to its model, also those of an agent that works under a plan of
your own, is checked against that one limit before it is sent, whoever it is for.

## How the limit works

- In any 24 hours the model uses about as much as the limit, never all of it at once: a third of
  it is there at most, and it comes back steadily, not at midnight.
- When nothing is left, the model is not asked, and what is being answered at that moment is
  stopped. It can start again once a little has come back; **Left** then shows the time,
  as `0% · 14:20`.
- A provider that refuses because a limit of its own is reached is not asked again for a while
  either: **Provider** shows `Limit reached`, with the time when the provider gave one.

What the model uses is measured in list prices:

- what the provider reports as the cost (OpenRouter does);
- else the prices in the model's entry of the model list
  (`"prices": {"input": 0.27, "output": 1.1}`, US dollars per million tokens,
  [Models and providers](/docs/configure/models/)); a model on your computer or your network has a
  low price of its own here;
- else an estimate from the tokens, or from the time when no tokens are reported.

So the limit also holds for a plan that charges nothing for each call. What you actually paid is
counted apart, below.

## When it is used up

- a conversation's turn ends with *the model's quota is used up*; the programs and reactions that
  run go on, and what came in for it waits for the next turn;
- `the-harness agent say` answers with that and exit status 3.

## Change the limit

```sh
the-harness usage --limit 10 --identity work
the-harness usage --limit none
the-harness usage --fill
```

`--fill` makes all of it available again. In the app it is **Budget & Autonomy**, in the terminal chat
`/usage limit 10`, `/usage limit none` and `/usage fill`. The limit is from 1 to 1000 dollars, and a
change holds at once.

A daily limit set in an earlier version becomes the 24-hour limit the first time the identity
starts. The daily number of calls without a price, the part kept back for you, and raising the limit for one day are
gone.

## See what it spent

```sh
the-harness usage
the-harness usage --range week --identity work
the-harness usage --range month
the-harness usage --from 2026-11-01 --to 2026-11-15 --json
```

It shows the limit and what is left of it, what was spent today, the calls with and without a price, and
each conversation and task that spent. `--range week` and `--range month` cover the last
7 and 30 days (`--from` and `--to` any days): the total, the calls by kind (with a price;
under your own plan, with what they would cost at list prices, which is not charged;
without a price), every day of the stretch, and the split by conversation and by task. In the
terminal chat, `/usage` shows the same, and the status line shows the identity with what
it spent today, for example `工作 (work) · today $0.46`.

OpenRouter can also put a limit with a daily reset on the key itself, which holds for
everything that uses the key.

## In Python

```python
from harness.sdk import Agent

work = Agent("work")
week = work.usage("week")          # "today", "week", "month", or start= and end= days
print(week["cost_usd"], week["calls"], [day["cost_usd"] for day in week["days"]])
print(week["by_chat"], week["by_task"], week["quota"]["left"])
work.quota(limit=10)               # limit=None: no limit
work.quota(fill=True)
```
