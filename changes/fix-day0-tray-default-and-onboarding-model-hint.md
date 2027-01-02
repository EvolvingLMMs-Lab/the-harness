---
agent: patch
app: patch
---

Prevent desktop tray polling (`/api/agent/life`, `/api/agent/pause`, `/api/agent/resume`) from implicitly creating a placeholder `default` identity on Day-0 cold boot before any partner exists, and refresh the frontend model state (`app.modelHint()`) when a model is connected in onboarding Step 1 and when the first partner is created in Step 3 so Messages no longer shows a stale "No model configured" banner.
