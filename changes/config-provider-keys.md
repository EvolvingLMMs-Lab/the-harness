---
core: patch
---
A provider's key given with `--identity` is refused instead of replacing or removing the key every identity uses. `the-harness config set` and `unset` of a provider's key answer in JSON with `--json`. `the-harness config show SECTION` says how to show a section whose settings are hidden instead of saying there is no such section. A setting saved with its default value is no longer marked as changed. An empty `--identity` given to `the-harness config` is refused instead of being read as no identity. An empty value for a provider's key is refused instead of removing the key that is kept. An identity's own value that equals the global one is no longer marked as changed.
