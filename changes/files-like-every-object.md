---
agent: minor
---
A file or directory in an agent's world is an object like every other: it can be created with permissions and programs of its own, wait for events, move, be a link, and contain objects. `create` of a directory takes these as `content`. Writing a file changes its bytes and leaves the rest. Every object can hold bytes, and one that is created where another was removed is a new object.
<!-- zh -->
Agent 的世界里，文件和目录跟别的对象一样：创建时可以带自己的权限和程序，可以等待事件、移动、作为链接、包含对象。目录的 `create` 用 `content` 接收这些字段。写文件只改字节，其余字段保留。每个对象的内容都可以放字节；在被移除的对象原处新建的，是一个新对象。
