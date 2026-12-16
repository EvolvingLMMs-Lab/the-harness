import test from 'node:test'
import assert from 'node:assert/strict'

globalThis.location ??= { search: '', href: 'http://127.0.0.1/', origin: 'http://127.0.0.1' }
globalThis.localStorage ??= { getItem: () => null, setItem: () => {}, removeItem: () => {} }

const { isMessageRecord, previewCard } = await import('./chat.js')

test('preview chat records are treated as visible message records', () => {
    assert.equal(isMessageRecord({ event: 'preview', url: 'http://127.0.0.1:5173', title: 'Vite Dev' }), true)
})

test('previewCard renders title, url, open-preview action, and escapes HTML', () => {
    const html = previewCard({
        event: 'preview',
        url: 'http://127.0.0.1:5173/?a=1&b=2',
        title: '<script>alert(1)</script> Demo',
    })
    assert.match(html, /data-act="open-preview"/)
    assert.match(html, /data-arg="http:\/\/127\.0\.0\.1:5173\/\?a=1&amp;b=2"/)
    assert.match(html, /&lt;script&gt;alert\(1\)&lt;\/script&gt; Demo/)
    assert.doesNotMatch(html, /<script>/)
    assert.doesNotMatch(html, /data-preview-path=/)
})

test('previewCard carries data-preview-path for host-served static previews', () => {
    const html = previewCard({
        event: 'preview',
        url: 'http://127.0.0.1:59123/s/abc123/',
        path: 'workspace/v2-handbook/index.html',
        title: 'V2 Handbook',
        preview_kind: 'static',
    })
    assert.match(html, /data-act="open-preview"/)
    assert.match(html, /data-preview-path="workspace\/v2-handbook\/index\.html"/)
    assert.match(html, /data-preview-title="V2 Handbook"/)
    assert.match(html, /<span class="code">workspace\/v2-handbook\/index\.html<\/span>/)
})
