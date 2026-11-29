import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

globalThis.location = { search: '' }
globalThis.document = {
    compatMode: 'CSS1Compat',
    activeElement: null,
    documentElement: { lang: 'en' },
    body: {},
    querySelector: () => null,
    querySelectorAll: () => [],
}

const i18n = await import('./i18n.js')
i18n.setLanguage('en')
const {
    attachmentExt,
    attachmentKind,
    renderAttachments,
} = await import('./attachments.js')

test('attachmentKind and attachmentExt classify images, markdown, json/code, pdf, and binary cleanly', () => {
    assert.equal(attachmentKind({ name: 'shot.png', mime: 'image/png' }), 'image')
    assert.equal(attachmentKind({ name: 'notes.md', mime: 'application/octet-stream' }), 'markdown')
    assert.equal(attachmentKind({ name: 'acp-config.json', mime: 'application/json' }), 'text')
    assert.equal(attachmentKind({ name: 'script.py', mime: 'application/octet-stream' }), 'text')
    assert.equal(attachmentKind({ name: 'spec.pdf', mime: 'application/pdf' }), 'pdf')
    assert.equal(attachmentKind({ name: 'archive.zip', mime: 'application/zip' }), 'binary')
    assert.equal(attachmentExt({ name: 'acp-config.json' }), 'json')
    assert.equal(attachmentExt({ name: 'shot.png' }), 'png')
})

test('composer renders both images and files using the same uniform clickable .att-card structure', () => {
    const html = renderAttachments([
        { name: 'screen.png', size: 42000, mime: 'image/png', previewUrl: 'blob:img1', state: 'done' },
        { name: 'acp-config.json', size: 2, mime: 'application/json', file: {}, state: 'done' },
        { name: 'report.pdf', size: 102400, mime: 'application/pdf', id: 'att_pdf1', state: 'failed', problem: { error: 'boom' } },
    ], 'composer', { identity: 'default', chat: 'main' })

    const cards = html.match(/class="att-card /g) || []
    assert.equal(cards.length, 3, 'every composer attachment must share uniform .att-card geometry')
    assert.ok(!html.includes('att-thumb'), 'legacy mismatched .att-thumb must not be emitted')
    assert.ok(!html.includes('att-chip'), 'legacy mismatched .att-chip must not be emitted')
    assert.match(html, /data-act="att-preview" data-scope="composer" data-idx="0"/)
    assert.match(html, /data-act="att-preview" data-scope="composer" data-idx="1"/)
    assert.match(html, /PNG · 41\.0 KB/)
    assert.match(html, /JSON · 2 B/)
    assert.match(html, /Upload failed/)
})

test('message mode renders clickable preview cards sharing one unified lightbox group across images and files', () => {
    const { imagesHtml, filesHtml } = renderAttachments([
        { name: 'pic.png', size: 1200, mime: 'image/png', id: 'att_img1' },
        { name: 'acp-config.json', size: 2, mime: 'application/json', id: 'att_json1' },
    ], 'message', { identity: 'default', chat: 'main' })

    assert.match(imagesHtml, /data-act="att-lightbox" data-idx="0"/)
    assert.match(filesHtml, /class="att-card msg-att-card" data-act="att-preview" data-idx="1"/)
    assert.ok(!filesHtml.includes('download="acp-config.json"'), 'clicking sent file card opens preview modal rather than forcing download')
    assert.match(filesHtml, /JSON · 2 B/)
})

test('app.css enforces identical 180x52 dimensions across all .att-card attachments', () => {
    const css = readFileSync(new URL('../app.css', import.meta.url), 'utf-8')
    assert.match(css, /\.att-card\s*\{[^}]*width:\s*180px[^}]*height:\s*52px/)
    assert.match(css, /\.att-media\s*\{[^}]*width:\s*38px[^}]*height:\s*38px/)
})
