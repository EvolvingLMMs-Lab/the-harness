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
    clampLightboxZoom,
    openAttachmentPreview,
    renderAttachments,
} = await import('./attachments.js')
const { overlayHost } = await import('./ui.js')

test('attachmentKind and attachmentExt classify images, video/audio, markdown, json/code, pdf, and binary cleanly', () => {
    assert.equal(attachmentKind({ name: 'shot.png', mime: 'image/png' }), 'image')
    assert.equal(attachmentKind({ name: 'clip.mp4', mime: 'video/mp4' }), 'video')
    assert.equal(attachmentKind({ name: 'clip.MP4', mime: 'application/octet-stream' }), 'video')
    assert.equal(attachmentKind({ name: 'voice.mp3', mime: 'audio/mpeg' }), 'audio')
    assert.equal(attachmentKind({ name: 'voice.wav', mime: 'application/octet-stream' }), 'audio')
    assert.equal(attachmentKind({ name: 'notes.md', mime: 'application/octet-stream' }), 'markdown')
    assert.equal(attachmentKind({ name: 'acp-config.json', mime: 'application/json' }), 'text')
    assert.equal(attachmentKind({ name: 'script.py', mime: 'application/octet-stream' }), 'text')
    assert.equal(attachmentKind({ name: 'spec.pdf', mime: 'application/pdf' }), 'pdf')
    assert.equal(attachmentKind({ name: 'archive.zip', mime: 'application/zip' }), 'binary')
    assert.equal(attachmentExt({ name: 'acp-config.json' }), 'json')
    assert.equal(attachmentExt({ name: 'shot.png' }), 'png')
    assert.equal(attachmentExt({ name: 'clip.mp4' }), 'mp4')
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
    assert.match(html, /<small class="att-sub">boom<\/small>/)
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

test('message mode keeps images in .msg-att-images across previewUrl, handoffUrls, server url, and missing-url fallback', () => {
    // 1. Local optimistic image (draft chat before upload: id=null, url='', previewUrl set)
    const opt = renderAttachments(
        [{ id: null, name: 'image.png', size: 24332, mime: 'image/png', url: '', previewUrl: 'blob:draft-img' }],
        'message',
        { identity: 'default', chat: '__draft__' },
    )
    assert.match(opt.imagesHtml, /class="msg-att-img"/)
    assert.match(opt.imagesHtml, /src="blob:draft-img"/)
    assert.equal(opt.filesHtml, '', 'optimistic image must render in the same image slot, never as a file card')

    // 2. Server-acknowledged image during preview handoff uses blob URL until server copy preloads
    const handoff = renderAttachments(
        [{ id: 'f09d087cc23', name: 'image.png', size: 24332, mime: 'image/png', url: '/api/app/attachments/f09d087cc23' }],
        'message',
        { identity: 'default', chat: 'c1', handoffUrls: { f09d087cc23: 'blob:draft-img' } },
    )
    assert.match(handoff.imagesHtml, /src="blob:draft-img"/)
    assert.equal(handoff.filesHtml, '')

    // 3. Even if an image lacks both previewUrl and url, it stays in .msg-att-images (never degrades to .msg-att-card)
    const missingUrl = renderAttachments(
        [
            { id: null, name: 'missing.png', size: 24332, mime: 'image/png', url: '' },
            { id: 'doc1', name: 'notes.md', size: 512, mime: 'text/markdown', url: '/api/app/attachments/doc1' },
        ],
        'message',
        { identity: 'default', chat: 'c1' },
    )
    assert.match(missingUrl.imagesHtml, /class="msg-att-img broken"/)
    assert.ok(!missingUrl.filesHtml.includes('missing.png'), 'image without URL must not degrade into a bubble file card')
    assert.match(missingUrl.filesHtml, /class="att-card msg-att-card" data-act="att-preview" data-idx="0"/)
})

test('app.css enforces identical 180x52 dimensions across all .att-card attachments', () => {
    const css = readFileSync(new URL('../app.css', import.meta.url), 'utf-8')
    assert.match(css, /\.att-card\s*\{[^}]*width:\s*180px[^}]*height:\s*52px/)
    assert.match(css, /\.att-media\s*\{[^}]*width:\s*38px[^}]*height:\s*38px/)
})

test('draft and sent PDFs share the lightbox preview and download URL without framing untrusted HTML', async () => {
    const nodes = new Map()
    const classList = { contains: () => false, toggle() {} }
    const dialog = {
        classList,
        setAttribute() {},
        addEventListener() {},
        showModal() { this.open = true },
        querySelector(key) {
            if (key === '.lb-img') return null
            if (!nodes.has(key)) nodes.set(key, { classList, querySelector: () => null, setAttribute(name, value) { this[name] = value } })
            return nodes.get(key)
        },
    }
    globalThis.document.createElement = () => dialog
    globalThis.document.body.appendChild = () => { dialog.isConnected = true }
    const payload = '%PDF-1.4\n'
    const draft = { name: 'draft.pdf', file: new Blob([payload], { type: 'application/octet-stream' }) }
    openAttachmentPreview([draft])
    const download = nodes.get('.lb-dl')
    const view = nodes.get('.lb-view')
    assert.match(download.href, /^blob:/)
    assert.equal(download.download, draft.name)
    assert.ok(view.innerHTML.includes(`<iframe class="lb-pdf" src="${download.href}"`))
    const bytes = await fetch(download.href)
    assert.equal(bytes.headers.get('Content-Type'), 'application/pdf')
    assert.equal(await bytes.text(), payload)

    const url = '/api/app/attachments/file0001?token=test'
    openAttachmentPreview([{ name: 'sent.pdf', mime: 'application/pdf', url }])
    assert.equal(download.href, url)
    assert.equal(download.download, 'sent.pdf')
    assert.ok(view.innerHTML.includes(`<iframe class="lb-pdf" src="${url}"`))

    openAttachmentPreview([{ name: 'unsafe.pdf', url: '/arbitrary.html' }])
    assert.equal(download.hidden, true)
    assert.doesNotMatch(view.innerHTML, /<iframe/)
})

test('immersive image lightbox clamps zoom bounds, keeps nav arrows clear of image, and mounts overlays in Top Layer dialog', () => {
    assert.equal(clampLightboxZoom(0.05), 0.25)
    assert.equal(clampLightboxZoom(10), 4)
    assert.equal(clampLightboxZoom(1.5), 1.5)
    assert.equal(clampLightboxZoom(Number.NaN), 1)

    // Without any open modal dialog, overlayHost targets document.body
    const bodyRef = globalThis.document.body
    globalThis.document.querySelectorAll = () => []
    assert.equal(overlayHost(), bodyRef)

    // When a modal <dialog open> is in the Top Layer, overlayHost targets the top-most open dialog
    const fakeDlg1 = { tagName: 'DIALOG', open: true }
    const fakeDlg2 = { tagName: 'DIALOG', open: true }
    globalThis.document.querySelectorAll = (sel) => (sel === 'dialog[open]' ? [fakeDlg1, fakeDlg2] : [])
    assert.equal(overlayHost(), fakeDlg2)
    globalThis.document.querySelectorAll = () => []

    const css = readFileSync(new URL('../app.css', import.meta.url), 'utf-8')
    assert.match(css, /dialog\.att-lightbox\.is-image\s*\{[^}]*inset:\s*0[^}]*width:\s*100%[^}]*height:\s*100%/)
    assert.match(css, /\.lb-frame\.is-image\s*\{[^}]*background:\s*transparent/)
    assert.match(css, /\.lb-frame\.is-image \.lb-stage\s*\{[^}]*padding:\s*24px 76px 76px/)
    assert.match(css, /\.lb-zoom-bar\s*\{/)
})
