---
agent: patch
---
Publish explicit JSON Schemas and descriptions for host `life__*` MCP tools (including `life__write_artifact`, `life__calendar`, `life__persona`, `life__intend`, `life__place_policy`, `life__tree_evolve`, and `life__read_skill`) and align native ACP reference notes to target `life__write_artifact` and host MCP tools instead of `<python>` blocks or private local artifact directories.
<!-- zh -->
为宿主暴露的 `life__*` MCP 工具（含 `life__write_artifact`、`life__calendar`、`life__persona`、`life__intend`、`life__place_policy`、`life__tree_evolve`、`life__read_skill`）补齐显式参数 Schema 与说明，并将原生 ACP 提示词对齐为优先调用宿主 `life__write_artifact` 等 MCP 工具，避免写入 Agent 本地私有目录或透出 `<python>` 指令。
