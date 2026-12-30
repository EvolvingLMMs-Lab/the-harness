# browser

The `browser` package gives the agent a background browser: an isolated headless Google Chrome in which it searches the web, opens pages and reads them, without your screen, mouse, keyboard or Chrome profile.

## Install

```bash
harness install browser
```

The app installs it the first time a conversation needs it. It installs Playwright into the worker's environment but does not download a browser: **Google Chrome must be installed** on this computer. It runs on Windows, macOS and Linux.

To record tiled browser windows (below), install ffmpeg as well.

## Use

Give the task with the command:

```bash
harness run "Find the opening hours of the city library and the nearest bus stop." --workspace browser
```

Without `--workspace` or `--folder`, it asks in a terminal where the task works: choose **Background browser**. To stop the question, set `session.environment` to `browser` under `/settings`.

The agent searches, opens URLs and reads the visible page text. The model reads the page text and links with `read_page()` and its controls with `elements()`, and sees the page when a program looks (`look()`). **Activity → Background browser** in the app previews the page without changing its viewport. Each new conversation starts with fresh cookies; follow-up messages in the same conversation keep its page. Use **Stop** and **Continue** to pause and resume; there is no foreground window to take over ([Interrupt and take over](https://harness.lmms-lab.com/docs/use/interrupt/)).

A program the agent writes looks like this:

```python
search_web("city library opening hours")
page = read_page()
print(page["title"], page["url"])
print(page["text"][:2000])
for link in page["links"][:10]:
    print(link["text"], link["url"])
navigate("https://example.org/library/hours")
page = read_page(offset=0, limit=12000)
if page["next_offset"]:
    more = read_page(offset=page["next_offset"])
```

### Several at once

Background browsers run side by side. Each conversation works in a workspace of its own: a worker with its own context (cookies, storage and pages kept apart) in a headless Chrome. By default, an idle Chrome is reused or a new one starts. **Settings › Safety & Defaults** sets how many browser, app, display and desktop workspaces work at once (**Workspace & Display defaults**) and how many headless Chromes they share (**Advanced**). At the workspace limit, a new conversation parks the one that has waited longest for you, or waits until one ends; **Restart** stops the workspaces no conversation uses.

For a suite, an experiment with `bench = "browser"` runs its seeds in N such workspaces at once with `--workspaces N`:

```bash
harness run my-browser-tasks.toml --workspaces 4
```

### Tiled windows and screen recording

To watch or record the background browsers, set `computer.browser_windows` to `tiled` and choose the screen region with `computer.browser_area`. Turn on `computer.record_screen` to record each conversation's tiled screen as `screen.mkv` beside its trace. Each frame records its wall-clock time. Use `harness replay` to turn the conversation and recording into a video. [Replay a run](https://harness.lmms-lab.com/docs/use/replay/)

On Linux, `browser_display` opens the tiled windows on another X display, such as a virtual screen, instead of this computer's own.

## What it provides

- **Bench `browser`**: an isolated headless Chrome for web search and browsing, one task, `free`, whose instruction is yours. It uses the `computer` embodiment.
- **Skill `browser`**:
  - `search_web(query)` searches the web in the background page; `read_page()` then reads the results.
  - `navigate(url)` opens an http(s) URL (one input step).
  - `elements(role=None, text=None, limit=200)` and `act(id, action, value)` use the desktop skill's interface on live controls in the current document. Each id belongs to that page and document.
  - `read_page(offset=0, limit=12000)` returns a dictionary with `text`, `links`, `url`, `title`, `offset`, `total_chars` and `next_offset`; continue at `next_offset` on a long page.
- **Workspace kind `browser`**: one of the environments a conversation chooses, in every frontend; another conversation can also take it with `use_environment("browser", why)`.

## Settings

Set in the app under **Settings › Safety & Defaults** (**Workspace & Display defaults** and **Advanced**) or in the terminal chat under `/settings`.

| Key | Default | |
|---|---|---|
| `mode` | `browser` | the kind the choice highlights before you have made one, once you have set it; `browser` is a background browser |
| `workspaces` | 0 | browser, app, display and desktop workspaces that work at once (0: no total limit); project folders have `workspace.workers` |
| `chromes` | 0 | headless Chromes the background browsers share (0: as many as needed); more use more memory, and a Chrome that crashes takes only its own conversations with it |
| `browser_locale` | `system` | the language the browser asks websites for: a tag such as `en-US`, or `system` |
| `browser_windows` | `off` | `off` (headless), or one window per conversation or agent: `tiled` in a grid or `cascade`, overlapping |
| `browser_area` | `0,0,1920,1080` | tiled, cascade: `x,y,width,height` of the part of the screen they open in |
| `browser_display` | empty | tiled, cascade: the X display the windows open on; empty is this computer's own screen |
| `record_screen` | `off` | `on` with tiled windows: record the screen for each conversation, for `harness replay` (needs ffmpeg) |
| `max_side` | 1920 | screenshots are scaled to at most this many pixels on the long side; the viewport is at most 1440 pixels wide |
| `step_limit` | 300 | browser input steps a conversation may take |

## Limits and known issues

- Element actions cover the top document and open shadow roots. The managed input path refuses opaque targets, including frames it cannot inspect.
- It browses and searches only: no native apps, no downloads, and no login handoff. When a site needs a login or blocks automated browsers, the agent reports it. To work in local apps, choose **This desktop** or **Apps in the background** (the `computer` package).
- It never uses desktop capture, global input, the system clipboard or your Chrome profile, so you can keep using the computer.
- Page content is treated as untrusted material, not as instructions.
- Every screenshot goes to the model provider with the request.
