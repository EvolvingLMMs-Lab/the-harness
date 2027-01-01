---
app: minor
agent: patch
---

- Unify first-run onboarding with the v2 partner creation card and owner profile step (Model → Profile → Partner), removing the legacy Ghost Bot wizard from onboarding and daily partner creation.
- Keep `Choose a model later` inside onboarding so users still configure their profile and create their first partner cleanly.
- Stop auto-creating a placeholder `default` bot on blank startup in `Service.start()` and `GET /api/agent/identities`, and show a clean zero-partner empty state in Messages until the first partner is created.
