---
agent: patch
---
Harden the L4 read-only shell classifier (`scope.py`) so chained shell wrappers, `python -c` write bypasses (`os.open`, `Path.open('w')`, variable modes, dynamic imports), command substitutions, and mutating flags (`find -delete`, `git -c`, `git diff --output`) cannot bypass foreign-place write isolation.
<!-- zh -->
加固 `scope.py` 中的 L4 只读 Shell 分类器，防止通过链式壳命令包装、`python -c` 写绕过（`os.open`/`Path.open('w')`/变量模式/动态导入）、命令替换以及危险子标志（`find -delete`/`git -c`/`git diff --output`）绕过跨目录写隔离。
