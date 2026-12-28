---
agent: patch
---
`the-harness agent restore --replace` keeps the private key of the identity it sets aside, as `key.json` in `agents/.ID.before-restore-TIME`. Before, the key of the backup took its place and the key of the one that was there was gone.
<!-- zh -->
`the-harness agent restore --replace` 会保留被替换身份的私钥：它在 `agents/.ID.before-restore-TIME` 里的 `key.json`。以前备份里的私钥直接覆盖了它，原来那把就没有了。
