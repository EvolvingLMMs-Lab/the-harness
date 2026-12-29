---
name: ui-review
description: Review or change the desktop app's interface (packages/app/ui/static) - pages, dialogs, menus, lists, styles, interface text. Use when building or altering any of them, when asked to audit or polish the UI, and before calling a visual change done.
---

# UI review

The app is a tool people keep open all day. Good here means familiar, quiet, and right in every state. The rules below say what to look at; the running page decides.

Read `Interface text` in `AGENTS.md` first. It wins over anything here.

## 1. Before changing anything

- Find the cause in the running page, not in the screenshot. One symptom usually has siblings: search for everything drawn by the same helper or class and fix it there.
- Look at how three mature apps do the same job. Take the habit (how it opens, closes, is searched), never the layout, the wording and the look together. If someone could name the app it came from, it is a copy.
- A reference image from the user covers only the aspect they name.
- Use what exists: `tokens.css` for colour, type, radius and motion; `ui.js` for dialogs, menus, confirmations, toasts and selects; `icons.js` for glyphs. Two surfaces for one job is a bug.

## 2. Run it on hostile data

```sh
python .claude/skills/ui-review/scripts/host.py
```

After a short wait it prints an address and serves this checkout from a throwaway folder, with no model calls and none of the user's data. Stand-ins that are not signed in take the place of the external agents (Claude Code, Codex and the others): none is started or installed. Files under `ui/static` are read from disk, so a reload shows an edit. Stop it with Ctrl+C. If you end the process instead, remove the folder it printed.

It holds what usually breaks: a one-letter name and a very long one, text without spaces, markup in names and messages, an empty chat, 600 messages in one chat, a room of everybody and a room of two. Two partners, Mika and Otto, work on whatever you say to them, a step a second: Mika calls programs, Otto is an external agent with tools of its own, "steps 2000" makes either take that many, "run" and a command has it executed, "ask" and a command has it requested, "fail" ends in an error, and with "no tokens" or "few tokens" in it they do not say what they used, or only a part. Add the value your change makes likely to the script, not to the page.

## 3. Go through every state

Operate the thing; a screenshot of its resting state proves little.

**Opening and closing**
- Every layer closes with Esc, a click outside, and the control that opened it. A menu above it closes first. Focus returns to where it was.
- The way out never scrolls away.
- Layers float over the work. They do not squeeze it.

**Content**
- Fixed-size boxes stay so: anything holding a portrait or icon sets its own size and does not shrink.
- Long text wraps where it identifies something, otherwise ends in an ellipsis with the whole in `title`. Paths and file names lose their middle. Numbers and dates are never cut.
- Actions at the end of a row stay reachable beside the longest name.
- Zero, one and very many: counts read right, an empty list says it is empty, a long one still scrolls smoothly.
- Lists and previews show words, not markup.

**Controls**
- Everything works from the keyboard, with a visible focus. What appears on hover also appears on focus.
- An icon alone has an `aria-label`. A toggle says its state.
- Hover, pressed, disabled, busy, failed: each looks different, and none moves its neighbours.
- A failure keeps what was typed and says what to do.
- What cannot be undone asks once, names its object, and starts on Cancel.

**Look**
- One thing leads on each surface. Use weight and colour before size.
- Rows that belong together share edges: labels, values, icons and buttons line up.
- Text has 4.5:1 contrast on the surface it is really on, field edges 3:1. Check raised and selected rows, not only the page.
- New colours, sizes and durations come from tokens.

**Motion**
- None for what is done all day or started from the keyboard.
- Otherwise it shows where a thing came from, uses the shared durations, and can be interrupted.
- With reduced motion the result is still noticeable.

## 4. Look at it in

Light and dark; 1280×842 and 700×600; Chinese and English. The Tauri window differs from a browser tab, so say when it was not tried.

Let transitions finish before measuring a style or taking a picture. Read the console too: an error there is a finding even if the page looks right.

## 5. Report

Reviewing only: list findings and change nothing. Changing: fix causes, then repeat the steps above on what changed and run its tests by name.

For each finding give what a person sees, how to reproduce it, the cause as `file:line`, and the fix. Order them: cannot do the task, wrong or unreadable, untidy. Say what was operated, what was only read in code, and what was not checked. Do not pad the list, and drop a finding that does not reproduce.

---

Ideas drawn from [break-ui and review-animations](https://github.com/emilkowalski/skills), [make-interfaces-feel-better](https://github.com/jakubkrehel/make-interfaces-feel-better), [Web Interface Guidelines](https://github.com/vercel-labs/web-interface-guidelines) and [impeccable](https://github.com/pbakaus/impeccable).
