---
title: "事件与反应层"
---

## `harness.runtime.events`

事件：一次运行中的信号，汇总在一份目录里。

执行的事件（Event）结束每一次有界执行，并交给回应它的规则（on()）；没人回应的事件结束运行它的单元，并到达模型（Escalation）。trace 记录（EVENTS）是运行写进 trace 的内容（core/trace.py），时间线、overlay、回放和导出的视频都由它绘制。一族记录是同一个 kind，用 action 区分（library），由 record_kind() 读取。

相关标识为 `action`。

### `Event`

```python
class Event
```

执行结束的原因：事件类型（上述内置类型或 guard 自定义动作）、来源（skill、guard、"shield"、"environment"）、详情及发生时的机器人步数。

#### `to_dict`

```python
def to_dict() -> dict
```

将事件转为普通字典。

### `input_refusal`

```python
def input_refusal(receipt, step)
```

从输入回执提取通道冲突或安全检查拒绝事件。动作执行成功时返回空值。

### `ExecutionTrace`

```python
class ExecutionTrace
```

一次有界执行做了什么，以及为何结束。

#### `ok`

```python
def ok() -> bool
```

执行是否正常结束（COMPLETED 或 PREDICATE_SATISFIED）。

#### `ticks`

```python
def ticks() -> int
```

执行消耗的机器人步数。

#### `to_dict`

```python
def to_dict() -> dict
```

将 trace 转为普通字典，包含 `ok`。

### `Escalation`

```python
class Escalation(Exception)
    __init__(trace: ExecutionTrace)
```

没有 handler 解决的事件，会结束当前程序。

### `ProgramFinished`

```python
class ProgramFinished(Exception)
    __init__(summary: str='')
```

程序调用了 finish()：自身检查表明任务完成。episode 结束，不再调用模型。

### `EpisodeEnded`

```python
class EpisodeEnded(Exception)
    __init__(trace: ExecutionTrace)
```

程序运行期间，环境终止或截断了 episode。

### `record_kind`

```python
def record_kind(record: dict) -> tuple[str, str | None]
```

trace 记录的 kind，以及一族记录（library）的 action。

### `step_of`

```python
def step_of(start: dict, end: dict, call: str | None=None) -> dict
```

把一次执行的 span_start 和 span_end（泳道 "skill"）当作它所属 skill 的一步，形状同 skill_step 记录（core/spans.py step），读者因此把两者同样看待。

## `harness.runtime.reactive.rules`

反应层是一棵反射树（`runtime/reactive/tree.py`）；反应代码在限制和时间预算下被调用（`runtime/reactive/rules.py`）。

### `ReactiveFault`

```python
class ReactiveFault(Exception)
```

失败的反应代码，带来源和原因。

### `call_reactive`

```python
def call_reactive(source: str, function: Callable, *args, budget_seconds: float) -> Any
```

在审计限制和时间预算下运行一个反应函数。

### `period`

```python
def period(budget_seconds)
```

一个控制周期：其中的反应调用共用 `budget_seconds`。
