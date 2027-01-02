---
core: minor
app: minor
agent: patch
---
Promote the owner profile to a first-class global identity decoupled from individual agents: add `bio` storage to `AuthStore`, support `bio` in `PATCH /api/me`, add `GET`/`PUT`/`DELETE /api/me/avatar` with 8 MB PNG/JPEG/WebP/GIF validation, mirror global owner name and bio into `agents/.owner.json` so all partners read it by default in `Identity.persona()`, add a dedicated `My Profile` (`个人资料`) global settings page (`account`), add `Edit profile…` (`编辑个人资料…`) to the top-left rail avatar menu, and render uploaded owner avatars live across the Rail, Messages, Group members, and Moments.
