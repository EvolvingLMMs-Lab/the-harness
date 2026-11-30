---
core: patch
---
A command the agent's program runs that opens a file of credentials (`cat .env`) or deletes outside its folder (`rm -rf ~/x`) now waits for you, as the program's own open or delete already did, whatever approvals.programs allows for other commands.
<!-- zh -->
agent 的程序运行的命令如果会打开凭据文件（如 `cat .env`）或删除它文件夹以外的东西（如 `rm -rf ~/x`），现在会先等你确认，与程序自己打开或删除时一致，不受 approvals.programs 对其他命令的设置影响。
