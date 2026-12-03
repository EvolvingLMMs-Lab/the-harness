---
core: patch
---
Accessing credential files or folders (such as `~/.ssh/config` or `.env`) during an owner-directed turn now prompts for one-time owner approval (including in Full Access mode) instead of being silently refused without an approval prompt; autonomous and non-owner turns remain refused.
<!-- zh -->
主人发起的对话在访问凭证文件或目录（例如 `~/.ssh/config` 或 `.env`）时，改为弹出一次性审批卡请主人批准（完整权限模式下同样需要确认），不再未经询问直接拒绝；后台自主轮次与非主人对话仍保持拒绝。
