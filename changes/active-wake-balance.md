---
agent: patch
---
Rebalanced autonomous wake framing so active personas naturally greet on first creation and open a read-only conversation when an existing user folder is connected via Open Folder (`ownership='user', aligned=False`), and clarified that `owner_active` tracks physical desktop input rather than chat online presence.
<!-- zh -->
平衡了自主唤醒提示词框架，避免过度偏向静默导致“主动”人设沉默不语；通过打开文件夹接入已有非空用户项目时默认标记为 `ownership='user', aligned=False` 以触发先只读了解再自然沟通，并明确 `owner_active` 仅表示物理桌面键鼠输入而非聊天离线状态。
