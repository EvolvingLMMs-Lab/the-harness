---
agent: patch
---
`the-harness calendar list --from` without `--to` ends at the same local time a week later, also in a week in which the clocks change. A stretch that ends before it starts is refused. `the-harness calendar add` and `move` confirm the time that was saved, so a local time the clocks skip shows as the time it became. A time that cannot be read is named in the error, also when it is the end. `the-harness calendar move` with an empty `--at` is an error. Seconds since the epoch are taken as text too, as the command line gives them.
<!-- zh -->
`the-harness calendar list --from` 不带 `--to` 时，结束于一周后的同一本地时间，换夏令时的那一周也一样。结束早于开始的时间段会被拒绝。`the-harness calendar add` 和 `move` 确认的是实际保存的时间，被夏令时跳过的本地时间会显示它变成的时间。无法识别的时间会在报错里指明，结束时间也一样。`the-harness calendar move` 的 `--at` 为空时报错。纪元秒数也可以写成文本，命令行给的就是这样。
