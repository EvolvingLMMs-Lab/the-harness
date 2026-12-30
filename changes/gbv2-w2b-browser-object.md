---
agent: minor
browser: minor
---
Add the browser world object: resident tabs, bookmarks, history and feeds behind one `self_browse` action, feed arrivals as exogenous world events, authorized local pages through `SharedSubstrate.resolve_uri()`, and a read-only owner preview of shared artifacts. `BrowserShield` accepts an optional local resolver; without one it stays http(s)-only.
