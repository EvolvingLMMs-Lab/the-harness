---
core: patch
workspace: patch
---
What a command writes is kept as the text it is, whatever the language of the system: on Windows a command gets a console in UTF-8, and a line in another encoding is read in the encoding of the system, here and on a machine reached over SSH. Commands no longer get variables whose names say private, auth, cookie, session or pass.
<!-- zh -->
命令写出的文字原样保存，与系统语言无关：Windows 上命令的控制台是 UTF-8，不是 UTF-8 的行按系统的编码读，本机和经 SSH 的机器都一样。名字里带 private、auth、cookie、session、pass 的环境变量不再交给命令。
