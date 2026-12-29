---
core: patch
app: patch
---
Each set of folders (`HARNESS_DATA`, `HARNESS_HOME`) has a login item of its own, so a first run in other folders no longer replaces or removes the one of the usual folders, whose name stays. Turning on what is on already leaves the login item as it is; `the-harness host install` still registers it again. An item that was registered with other folders before has the usual name: `the-harness host uninstall` without the two variables removes it.
<!-- zh -->
每一套目录（`HARNESS_DATA`、`HARNESS_HOME`）有自己的登录项，换个目录走一遍首次启动，不会再覆盖或删掉默认目录的那一个；默认目录的登录项名字不变。已经打开时再打开，登录项保持原样；`the-harness host install` 仍会重新注册。以前在别的目录下注册的登录项用的是默认名字，不设这两个变量运行 `the-harness host uninstall` 可以移除。
