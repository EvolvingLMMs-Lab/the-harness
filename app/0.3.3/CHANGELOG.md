# Changelog

## 0.3.3

- Depends on computer: bringing the chat's window to the front and the overlay's DPI awareness are the computer package's window helpers.

## 0.3.2

- For the harness 0.65: the chat adds up each model call's `usage.cost_usd`.

## 0.3.1

- One timeline: timeline.js is the only drawing of it (the app, the developer page, the overlay and a
  video's /replay page), and it draws the host's lanes (GET /api/lanes, core/lanes.py): model.js no
  longer computes lanes, spans' lanes or markers. Its style is one timeline.css.
- No text by the bars, in every view: no bar names and no line of what the model streams (the
  conversation shows it); the lanes' names and the time axis stay, a hover still names a bar.
- A video's frame: three cards apart on a dark backdrop. The conversation is a narrow light card, its
  steps as small rows with an icon. The screen is a large card with rounded corners. The timeline is a
  slim card across the bottom, as high as its lanes.

## 0.3.0

- For the harness 0.59: harness app (with harness ui folded in: --runs DIR) and harness timeline are the package's commands; the chat skill is the package's.

## 0.2.0

- For the harness 0.58: Its windows are its own library (harness_app: the app's window, the timeline overlay), which the session host and the frontends reach through its host module.

## 0.1.0

- First release as a package of its own (moved out of the harness core).
