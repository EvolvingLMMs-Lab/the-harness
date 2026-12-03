---
core: minor
agent: minor
---
Align the permission and authority model cleanly along two orthogonal axes: owner chat execution modes (`plan` / `ask` / `auto` / `full`) govern owner-directed turns—with Full Access running without approval prompts and Auto asking before out-of-bounds sends, deletes, or credential access—while autonomous background turns follow `Auth_t(e) = Cap(e) ∩ Norm_t(e)` with free cleanup in the agent's own personal workspace, per-effect scoped norms that autonomous turns can tighten but only the owner can lift or relax, and shell prose stripping so PR bodies or commit messages mentioning credential paths no longer trigger false positives.
<!-- zh -->
按权责对等原则彻底理顺两套正交权限轴：主人发起的对话完全由执行模式（`plan` / `ask` / `auto` / `full`）决定，其中「完整权限」真正免审批直接执行、「自动模式」在工作区内可逆操作免问而越界发送/删除与凭证访问弹一次性审批；后台自主轮次严格遵守 `Auth_t(e) = Cap(e) ∩ Norm_t(e)`，个人空间内自主增删不再找主人审批，场所协作规范支持按效应细粒度收放且自主轮次只能收紧、不能自解主人约束，同时修复 shell 文本载荷（如 PR 正文、commit 信息）提到凭证路径时的误判。
