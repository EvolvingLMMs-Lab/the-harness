import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const STATIC = path.resolve(HERE, '..')
const read = (rel) => fs.readFileSync(path.join(STATIC, rel), 'utf8')

test('Zero bundled demo stickers remain and picker supports search, auto-favorite, upload, and right-click save', () => {
    assert.equal(fs.existsSync(path.join(STATIC, 'stickers')), false, 'static/stickers demo assets must be removed')

    const extras = read('js/talk_extras.js')
    const talk = read('js/talk.js')
    const api = read('js/api.js')
    const css = read('talk.css')

    // No hardcoded demo sticker IDs anywhere in talk_extras.js or talk.js
    assert.doesNotMatch(extras, /aqing_ok|mika_sparkle|bloo_hug|neon_peek/)
    assert.doesNotMatch(talk, /STICKER_IDS|\/static\/app\/stickers\//)

    // Expression picker has Emoji + Stickers tabs, search input, upload button, local favorites, and remote auto-save
    assert.match(extras, /data-exp-tab="emoji"/)
    assert.match(extras, /data-exp-tab="stickers"/)
    assert.match(extras, /class="tk-exp-search"/)
    assert.match(extras, /data-exp="upload"/)
    assert.match(extras, /stickersApi\.list\(/)
    assert.match(extras, /stickersApi\.search\(/)
    assert.match(extras, /stickersApi\.saveRemote\(/)
    assert.match(extras, /stickersApi\.use\(/)
    assert.match(extras, /stickersApi\.pin\(/)
    assert.match(extras, /stickersApi\.remove\(/)
    assert.match(extras, /export async function saveImageUrlAsSticker/)

    // Talk uses dynamic sticker media route and allows saving chat stickers/images to favorites
    assert.match(talk, /stickersApi\.mediaUrl\(m\.sticker_id\)/)
    assert.match(talk, /saveImageUrlAsSticker\(/)

    // API client exposes /api/app/stickers and /api/app/sticker_media
    assert.match(api, /export const stickers = \{/)
    assert.match(api, /\/api\/app\/stickers/)
    assert.match(api, /\/api\/app\/sticker_media/)

    // CSS stays token-only (no raw hex) and preserves 120px sticker sizing
    assert.match(css, /\.tk-sticker\s*\{[^}]*max-width:\s*120px[^}]*max-height:\s*120px/)
    assert.doesNotMatch(css, /#[0-9a-fA-F]{3,8}\b/)
})
