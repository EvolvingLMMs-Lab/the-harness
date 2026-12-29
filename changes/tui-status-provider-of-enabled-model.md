---
core: patch
---
`/status` in the terminal chat names the provider of the model in use when `config.toml` chooses none: the first enabled entry of `models.json`, as `the-harness status` does. Before, it checked OpenRouter.
<!-- zh -->
`config.toml` 没有选定模型时，终端聊天里的 `/status` 显示实际所用模型的提供方，即 `models.json` 里第一个启用的条目，与 `the-harness status` 一致。以前它检查的是 OpenRouter。
