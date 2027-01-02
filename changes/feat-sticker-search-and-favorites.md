---
app: minor
agent: patch
---

Remove the 9 bundled demo stickers and replace them with a WeChat-style user sticker library and pluggable search:

- **Zero bundled default stickers**: Deleted `packages/app/ui/static/stickers/*.webp` and the hardcoded `STICKERS` whitelist. Fresh installs start with a clean empty favorites library.
- **Local user sticker library & media proxy** (`packages/app/harness_app/stickers.py`, `/api/app/stickers`, `/api/app/sticker_media`): Stores user-saved stickers under `<HARNESS_DATA>/stickers/` with SHA-256 deduplication, strict PNG/JPEG/GIF/WebP magic-byte validation, recency/pin sorting, soft-delete (so historical chat stickers never break), and an allowlisted HTTPS preview proxy with local disk caching.
- **Pluggable online sticker search**: Built-in keyless open-source index (`getActivity/EmojiPackage` + `zhaoolee/ChineseBQB`, cached locally for 7 days) plus optional KLIPY live API (`HARNESS_KLIPY_API_KEY`). Sending any online search result automatically downloads and saves it to the user's local favorites with its search tags.
- **Updated Messages picker & context menu**: Clean `表情` / `表情包` tabs, debounced keyword search matching saved favorites first then online hits, `+` local file upload, right-click pin/remove on saved stickers, and right-click `添加到表情` on chat stickers and images.
- **Partner sticker context**: `TalkReplyBridge` resolves saved sticker titles/tags so partners understand what sticker was sent.
