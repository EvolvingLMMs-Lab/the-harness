import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.location = { search: '' }

const { hydrateLocalMedia } = await import('./place_media.js')

test('local media of messages is read through the host, in the scope of the conversation', async () => {
    const attrs = new Map([['data-local-media', 'exports/demo.mp4']])
    const el = { isConnected: true, getAttribute: (k) => attrs.get(k) || null, setAttribute: (k, v) => attrs.set(k, String(v)) }
    const root = { querySelectorAll: (sel) => (sel === '[data-local-media]' ? [el] : []) }
    let scope = { chat: 'main' }
    const app = { identity: { id: 'neon' }, chat: 'main', chatScope: () => scope }
    hydrateLocalMedia(root, app)
    assert.match(attrs.get('src'), /^\/api\/app\/place_file\?identity=neon&chat=main&path=exports%2Fdemo\.mp4&raw=1/)
    scope = { workspace: '/App/terminal/x' }
    app.identity = { id: 'other' }
    hydrateLocalMedia(root, app)
    assert.match(attrs.get('src'), /identity=other&workspace=%2FApp%2Fterminal%2Fx/)
})
