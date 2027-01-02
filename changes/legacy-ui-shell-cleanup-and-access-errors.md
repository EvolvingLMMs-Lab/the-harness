---
core: patch
app: patch
---
Remove CSS-hidden legacy Workspace chrome and dead views (`commons.js`, `optimize.js`, duplicate `pages/packages.js`, and unused `openBotWizard`), unify Inbox and Modules & Extensions routing, move the app update banner to a shell-visible slot with full unified-page restart restoration, fix `pages/access.js` so skill load errors display with a failed badge and actual error detail instead of "global off", complete Command Palette entries, and decouple global Settings pages and pulse polling from single-partner workspace state.
