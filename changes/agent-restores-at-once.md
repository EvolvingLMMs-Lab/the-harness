---
agent: patch
---
Two `the-harness agent restore` commands over the same identity at once run one after the other. Before, the second could set aside a folder the first had only half copied, and the identity or its kept copy lost files.
<!-- zh -->
同时对同一个身份运行两个 `the-harness agent restore` 时，现在会依次执行。以前第二个可能把第一个只复制了一半的文件夹挪走，使该身份或其保留的副本丢失文件。
