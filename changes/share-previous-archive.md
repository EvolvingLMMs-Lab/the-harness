---
core: patch
---
`the-harness share` to an archive that is already there no longer packs the earlier archive's files into the new one when the package is named `previous`: memory entries shared once with `--with-memory` stay out of a later share without it.
