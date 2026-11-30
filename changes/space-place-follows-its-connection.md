---
core: patch
agent: patch
---
A connected space follows its connection: it shows as offline while the space cannot be reached,
enters again when the space restarts or comes back, and starts again the process of a space it
serves when that process ends; the agent then hears what happened there meanwhile. An action in
a space answers with the outcome as the space gave it, its reason's text and details included,
and an action whose outcome does not come in time answers `unknown` with its ID instead of an
empty timeout error.
<!-- zh -->
已连接的空间会跟随连接状态：空间无法访问时显示为离线，空间重启或恢复后重新进入，它所启动的空间进程退出后会重新启动；
之后智能体仍能收到期间空间里发生的事。在空间中的动作返回空间给出的完整结果，包括原因的文字和细节；
迟迟没有结果的动作返回带有动作 ID 的 `unknown`，而不再是没有内容的超时错误。
