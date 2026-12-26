# documents

`harness_documents.extract` reads the text out of a file and gives it as content blocks of the Agent Client Protocol.

| Path | Purpose |
| --- | --- |
| `harness_documents/__init__.py` | `extract`: standard library and `harness.sdk` only, so it is always there. |
| `harness_documents/worker.py` | What reads a file, in a process of its own for each, with the libraries of `LIBRARIES`. |

The libraries are installed when a file needs them for the first time, into an environment of their own (`HOME/envs/documents/<hash>/`). They are not part of the
installer. All have permissive licenses; chardet, which tells the encoding of a text that is not UTF-8, is 0BSD from 7.3.0 on. CHOICE, REPLACEABLE: which library does that.

Not read: `.doc`, `.ppt`, `.odt`, `.odp`, `.msg`; images are not recognised (no OCR). A page of a PDF that has no text is given as an image.
