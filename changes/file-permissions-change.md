---
agent: minor
---
The permissions of a file or directory in an agent's world can be changed after it was created, with its program `change_permissions`. At first only the object that created it may call that, which its permissions say and which can be changed too; of a file that a command made every object may.
<!-- zh -->
Agent 的世界里，文件和目录建好之后可以改权限，用它自己的程序 `change_permissions`。起初只有创建它的那个对象能调用这一段：这写在它的权限里，也可以改。命令新建的文件，所有对象都能调用。
