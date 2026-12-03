---
core: patch
agent: minor
app: minor
---
Retired identities can now be re-enabled directly from Settings › Profile & Persona, the Ghost Bot switcher, or `the-harness agent unretire ID`, removing `retired.json`, clearing any persisted pause state, and restarting the identity in the running host.
<!-- zh -->
已在此设备停用的身份现在可以直接在「设置 › 概览与人设」、Ghost Bot 切换菜单或命令行 `the-harness agent unretire ID` 中一键重新启用，会自动移除 `retired.json`、清除停用时的暂停状态并在后台重新拉起运行。
