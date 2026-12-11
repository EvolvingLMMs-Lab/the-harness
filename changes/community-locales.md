---
---
app: patch
---
A community language is a catalog keyed by the English string (`packages/app/ui/static/locales/<code>.json`), read by the desktop page with English fallback; `general.language` accepts a language code as well as `system`, `zh` and `en`. English and Chinese keep the strings their call sites already hold, so no call site changes and a partial catalog works.
