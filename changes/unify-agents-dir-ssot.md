### English
- Unify `PartnerService` and `harness_agent` onto a single `agents/` directory root when `HARNESS_DATA` and `HARNESS_HOME` are separate (as in installed desktop builds), materialize native partner identity files (`identity.json`, `IDENTITY.md`, `SOUL.md`, `USER.md`, `workspace/`) on `POST /api/partners`, and keep disk edits and `partners` metadata synchronized across Workspace, Customize, and Settings.

### 中文
- 统一 `PartnerService` 与 `harness_agent` 在 `HARNESS_DATA` 与 `HARNESS_HOME` 分离（真实桌面安装环境）时的唯一 `agents/` 目录真源，在 `POST /api/partners` 创建伙伴时同步落盘底层身份文件（`identity.json`、`IDENTITY.md`、`SOUL.md`、`USER.md`、`workspace/`），并保持磁盘与 `partners` 元数据在工作区、自定义与设置页之间的双向同步。
