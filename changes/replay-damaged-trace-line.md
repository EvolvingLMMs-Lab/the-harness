---
core: patch
---
A trace with a line that is valid JSON but no record (`null`, a list) makes `the-harness replay` fail with an error that names the line, not a Python traceback.
