---
core: minor
agent: minor
app: minor
external-agents: minor
documents: minor
---

A Ghost Bot sees what is in a message besides words: pictures, documents, audio, video and any other file, in the order they were sent, and the same in moments, groups, its work directory and the showcase. Of a document its model does not take (Word, PowerPoint, spreadsheets, PDF, HTML, mail, EPUB, RTF, text in other encodings) it is given the text, and images of PDF pages without text; an external agent also gets the file itself. It can send files and pictures of its own, and keep an attachment as a file. What reads documents is the new package `documents`; its libraries are installed when a document needs them for the first time. `POST /api/agent/say` takes `content`, a list of content blocks, in place of `files`. Old messages become as new ones once; an earlier version does not open a world after that.
