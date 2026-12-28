---
core: patch
---
`the-harness update --check` and `/update` say that PyPI did not answer when the last answer kept is more than a day old, instead of calling this version the newest. A kept answer that names a newer release is still shown.
