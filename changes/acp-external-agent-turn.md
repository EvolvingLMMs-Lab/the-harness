---
acp: patch
---
A prompt sent through `the-harness acp` ends when a model that is another coding agent (Codex, Claude Code and others connected as `acp:` providers) finishes its turn, with that agent's own stop reason, so the editor's thread takes the next prompt instead of waiting until it is cancelled.
<!-- zh -->
通过 `the-harness acp` 发的 prompt，在模型是另一个 coding agent（以 `acp:` provider 接入的 Codex、Claude Code 等）时，现在会随它这一轮结束而结束，并带上它自己的 stop reason；编辑器的线程可以接着发下一个 prompt，不必等到取消。
