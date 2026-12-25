---
agent: minor
---
Every object in an agent's world emits a signal. The world determines its strength when the object is created, and nothing changes it; it is received the weaker the more steps away. Programs can read the signals received at a location and wait for one to arrive. A world written by an earlier version is brought to the present format in place and is no longer put aside for a new one.
<!-- zh -->
Agent 的世界里，每个对象都发出信号。信号的强度在对象被创建时由世界确定，之后不变；离得越远，接收到的越弱。程序可以读取一个位置上接收到的信号，也可以等待信号到达。旧版本留下的世界会就地升级到新格式，不再被挪开换成新的。
