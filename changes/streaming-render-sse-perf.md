---
patch:
  - "Fix severe UI and host lag during streaming model output (especially in math-heavy chats) by caching rendered Markdown/KaTeX for settled messages, coalescing SSE live updates on both backend and frontend, patching the live reply DOM in place, and caching unchanged chat metadata and context summaries."
---
