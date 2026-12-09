---
agent: patch
app: patch
---
Stop first-run and restarted Ghost Bot instances from firing autonomous `world.ready` wakes before a chat's effective model and required credentials are ready, classify missing `*_API_KEY` configuration failures as non-recoverable `config_error` without overriding HTTP 429 rate limits, record the failing turn's actual model/provider on new `error` events (labeling legacy fallback explicitly as current model in "Copy error"), and restrict the error card's "Retry" button to confirmed owner turns while preserving attachments and offering "Continue" after tool/cell steps.
<!-- zh -->
修复 Ghost Bot 首次启动与重启恢复时在对话实际模型或必填 API Key 尚未就绪前抢跑 `world.ready` 触发 `OPENROUTER_API_KEY` 报错的问题；将缺失 `*_API_KEY` 与未配置模型归类为不可恢复的 `config_error`（且不影响 HTTP 429 限流分类）；在新写入的 `error` 记录中持久化实际失败轮次的模型与来源（对旧记录的回退则显式标注为“当前模型”）；并将错误卡片的「重试」按钮严格限定在已确认的 owner 回合（保留附件重放，并在已执行工具/代码步骤后改为「继续」）。
