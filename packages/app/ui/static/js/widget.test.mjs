import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.location = { search: '' }
globalThis.document = {
    documentElement: { lang: 'en', dataset: { theme: 'dark' } },
    querySelector: () => null,
    querySelectorAll: () => [],
}

const {
    WIDGET_SANDBOX,
    WIDGET_CSP,
    MIN_INLINE_HEIGHT,
    MAX_INLINE_HEIGHT,
    MAX_BRIDGE_TEXT,
    buildSrcdoc,
    clampInlineHeight,
    handleHostMessage,
    syncWidgetThemes,
    _resetWidgetRegistryForTest,
    _registerWidgetFrameForTest,
} = await import('./widget.js')

// Assertions below check English action labels, independent of the OS locale.
const { setLanguage } = await import('./i18n.js')
setLanguage('en')

test('sandbox and CSP strictly isolate interactive widgets from host origin and external network', () => {
    assert.equal(WIDGET_SANDBOX, 'allow-scripts')
    assert.doesNotMatch(WIDGET_SANDBOX, /allow-same-origin/i)
    assert.doesNotMatch(WIDGET_SANDBOX, /allow-top-navigation/i)
    assert.match(WIDGET_CSP, /default-src 'none'/)
    assert.match(WIDGET_CSP, /script-src 'unsafe-inline'/)
    assert.match(WIDGET_CSP, /media-src data: blob:/)

    // User-supplied permissive CSP meta tag is stripped so it cannot weaken host CSP
    const raw = '<!doctype html><html><head><meta http-equiv="Content-Security-Policy" content="default-src *"><title>T</title></head><body><div id="a">hi</div></body></html>'
    const doc = buildSrcdoc(raw, { theme: 'light', locale: 'zh', mode: 'inline', token: 'tok-1' })
    assert.doesNotMatch(doc, /default-src \*/)
    assert.match(doc, /default-src 'none'/)
    assert.match(doc, /data-theme="light"/)
    assert.match(doc, /height:auto !important/)
    assert.match(doc, /window,\s*'harness'/)

    // Fragment without <html>/<head> is wrapped cleanly
    const frag = buildSrcdoc('<button>Pick M1</button>', { theme: 'dark', mode: 'panel', token: 'tok-2' })
    assert.match(frag, /^<!DOCTYPE html><html[^>]*data-theme="dark"/)
    assert.match(frag, /<button>Pick M1<\/button>/)
})

test('clampInlineHeight enforces minimum and maximum inline bounds', () => {
    assert.equal(clampInlineHeight(20), MIN_INLINE_HEIGHT)
    assert.equal(clampInlineHeight(320.2), 321)
    assert.equal(clampInlineHeight(2400), MAX_INLINE_HEIGHT)
    assert.ok(clampInlineHeight(NaN) >= MIN_INLINE_HEIGHT)
})

test('postMessage bridge verifies source + token, clamps resize, and gates send on userGesture + cooldown', () => {
    _resetWidgetRegistryForTest()
    const posted = []
    const contentWindow = { postMessage: (msg) => posted.push(msg) }
    const containerClasses = new Set()
    const container = {
        classList: {
            toggle(cls, force) {
                if (force) containerClasses.add(cls)
                else containerClasses.delete(cls)
            },
        },
    }
    const iframe = { isConnected: true, contentWindow, style: { height: '' } }
    const drafts = []
    const sends = []
    const app = {
        widgetDraft: (t) => drafts.push(t),
        widgetSend: (t) => sends.push(t),
    }

    _registerWidgetFrameForTest(iframe, {
        token: 'secret-tok',
        mode: 'inline',
        name: 'logo.html',
        container,
        app,
        lastSendAt: 0,
    })

    // Wrong token or wrong source must be rejected
    assert.equal(handleHostMessage({ source: contentWindow, data: { ch: 'harness-widget', token: 'wrong', type: 'resize', height: 300 } }), false)
    assert.equal(handleHostMessage({ source: {}, data: { ch: 'harness-widget', token: 'secret-tok', type: 'resize', height: 300 } }), false)
    assert.equal(iframe.style.height, '')

    // Valid resize clamps height and toggles is-capped
    assert.equal(handleHostMessage({ source: contentWindow, data: { ch: 'harness-widget', token: 'secret-tok', type: 'resize', height: 340 } }), true)
    assert.equal(iframe.style.height, '340px')
    assert.equal(containerClasses.has('is-capped'), false)

    assert.equal(handleHostMessage({ source: contentWindow, data: { ch: 'harness-widget', token: 'secret-tok', type: 'resize', height: 1500 } }), true)
    assert.equal(iframe.style.height, `${MAX_INLINE_HEIGHT}px`)
    assert.equal(containerClasses.has('is-capped'), true)

    // Draft trims and caps text length
    const huge = 'x'.repeat(MAX_BRIDGE_TEXT + 50)
    assert.equal(handleHostMessage({ source: contentWindow, data: { ch: 'harness-widget', token: 'secret-tok', type: 'draft', text: `  ${huge}  ` } }), true)
    assert.equal(drafts.length, 1)
    assert.equal(drafts[0].length, MAX_BRIDGE_TEXT)

    // Send without userGesture is blocked
    assert.equal(handleHostMessage({ source: contentWindow, data: { ch: 'harness-widget', token: 'secret-tok', type: 'send', text: 'Pick M1', userGesture: false } }), false)
    assert.equal(sends.length, 0)

    // Send with real userGesture succeeds once, then cooldown blocks immediate duplicate
    assert.equal(handleHostMessage({ source: contentWindow, data: { ch: 'harness-widget', token: 'secret-tok', type: 'send', text: 'Pick M1', userGesture: true } }), true)
    assert.deepEqual(sends, ['Pick M1'])
    assert.equal(handleHostMessage({ source: contentWindow, data: { ch: 'harness-widget', token: 'secret-tok', type: 'send', text: 'Spam M2', userGesture: true } }), false)
    assert.equal(sends.length, 1)

    // Live theme sync posts to connected iframes with matching token
    syncWidgetThemes('light')
    assert.equal(posted.length, 1)
    assert.equal(posted[0].type, 'theme')
    assert.equal(posted[0].theme, 'light')
    assert.equal(posted[0].token, 'secret-tok')
    assert.ok(posted[0].vars['--bg'])
    assert.ok(posted[0].vars['--accent'])

    _resetWidgetRegistryForTest()
})

test('hydrateWidgets mounts inline video artifacts and local Markdown media via authenticated raw routes', async () => {
    const { hydrateWidgets } = await import('./widget.js')
    const { artifactCard } = await import('./chat.js')

    const cardHtml = artifactCard({
        name: 'cover.mp4',
        title: 'Cover video',
        mime: 'video/mp4',
        display: 'inline',
        rev: 'abc123',
        summary: '5.75s pacing',
    }, false)
    assert.match(cardHtml, /class="pe art-vid-card"/)
    assert.match(cardHtml, /data-art-vid-name="cover\.mp4"/)
    assert.match(cardHtml, /data-art-vid-rev="abc123"/)

    const created = []
    const prevCreate = globalThis.document.createElement
    globalThis.document.createElement = (tag) => {
        const attrs = new Map()
        const el = {
            tagName: tag.toUpperCase(),
            attrs,
            setAttribute(k, v) { attrs.set(k, String(v)) },
            getAttribute(k) { return attrs.get(k) || null },
        }
        created.push(el)
        return el
    }
    try {
        const stage = { innerHTML: '', children: [], appendChild(c) { this.children.push(c) } }
        const vidCard = {
            isConnected: true,
            getAttribute(k) {
                return ({
                    'data-art-vid-key': 'vid:cover.mp4:abc123',
                    'data-art-vid-name': 'cover.mp4',
                    'data-art-vid-rev': 'abc123',
                })[k] || ''
            },
            querySelector(sel) { return sel === '.art-vid-stage' ? stage : null },
        }
        const mdVidAttrs = new Map([['data-local-media', 'exports/demo.mp4']])
        const mdVid = {
            isConnected: true,
            getAttribute(k) { return mdVidAttrs.get(k) || null },
            setAttribute(k, v) { mdVidAttrs.set(k, String(v)) },
        }
        const root = {
            querySelectorAll(sel) {
                if (sel === '.pe.art-vid-card[data-art-vid-key]') return [vidCard]
                if (sel === '[data-local-media]') return [mdVid]
                return []
            },
        }
        hydrateWidgets(root, { identity: { id: 'neon' }, chat: 'c1' })
        assert.equal(stage.children.length, 1)
        const vidEl = stage.children[0]
        assert.equal(vidEl.tagName, 'VIDEO')
        assert.equal(vidEl.controls, true)
        assert.match(vidEl.src, /^\/api\/app\/artifact\?.*name=cover\.mp4.*raw=1/)
        assert.match(mdVidAttrs.get('src') || '', /^\/api\/app\/place_file\?.*path=exports%2Fdemo\.mp4.*raw=1/)

        // Re-hydrating an image card under a different identity/chat must refresh src even with same key
        const imgStage = { innerHTML: '', children: [], appendChild(c) { this.children.push(c) } }
        const imgCard = {
            isConnected: true,
            getAttribute(k) {
                return ({
                    'data-art-img-key': 'img:box.png:abc123',
                    'data-art-img-name': 'box.png',
                    'data-art-img-rev': 'abc123',
                    'data-art-img-title': 'Box',
                })[k] || ''
            },
            querySelector(sel) {
                if (sel === '.art-img-stage') return imgStage
                if (sel === 'img.art-img') return imgStage.children[0] || null
                return null
            },
        }
        const imgRoot = {
            querySelectorAll(sel) {
                if (sel === '.pe.art-img-card[data-art-img-key]') return [imgCard]
                return []
            },
        }
        hydrateWidgets(imgRoot, { identity: { id: 'bot-a' }, chat: 'main' })
        assert.match(imgStage.children[0].src, /identity=bot-a&chat=main&name=box\.png/)
        hydrateWidgets(imgRoot, { identity: { id: 'bot-b' }, chat: 'main' })
        assert.match(imgStage.children[imgStage.children.length - 1].src, /identity=bot-b&chat=main&name=box\.png/)
    } finally {
        globalThis.document.createElement = prevCreate
    }
})

test('buildSrcdoc ignores decoy <head>/<html> inside comments, raw-text tags, and attributes and hardens bridge', async () => {
    const commentDecoy = '<!-- <head> --><html><body>hi</body></html>'
    const out1 = buildSrcdoc(commentDecoy, { theme: 'dark', locale: 'en', mode: 'inline', token: 'tok-c' })
    const cspIdx1 = out1.indexOf('http-equiv="Content-Security-Policy"')
    const commentEnd1 = out1.indexOf('-->')
    assert.ok(cspIdx1 > commentEnd1 && commentEnd1 !== -1, 'CSP meta must be injected outside HTML comments')

    const styleDecoy = '<style>/* <head> */</style><html><body>hi</body></html>'
    const out2 = buildSrcdoc(styleDecoy, { theme: 'dark', locale: 'en', mode: 'inline', token: 'tok-s' })
    const cspIdx2 = out2.indexOf('http-equiv="Content-Security-Policy"')
    const styleEnd2 = out2.indexOf('</style>')
    assert.ok(cspIdx2 > styleEnd2 && styleEnd2 !== -1, 'CSP meta must not be injected inside <style>')

    const attrDecoy = '<div title="<head>">hi</div>'
    const out3 = buildSrcdoc(attrDecoy, { theme: 'light', locale: 'en', mode: 'inline', token: 'tok-a' })
    assert.ok(out3.indexOf('http-equiv="Content-Security-Policy"') < out3.indexOf('<div title="<head>">'))

    // Bridge script must not leak TOKEN through mutable Object.assign and must bind native getters
    assert.doesNotMatch(out1, /Object\.assign\s*\(/)
    assert.match(out1, /window\.parent\.postMessage\.bind\(window\.parent\)/)
    assert.match(out1, /Navigator\.prototype,\s*'userActivation'/)

    // Guard against regressions of raw SVG innerHTML XSS in Commons/Showcase and unescaped DOM interpolations
    const fs = await import('node:fs')
    const path = await import('node:path')
    const { fileURLToPath } = await import('node:url')
    const dir = path.dirname(fileURLToPath(import.meta.url))
    const commonsSrc = fs.readFileSync(path.join(dir, 'commons.js'), 'utf8')
    assert.doesNotMatch(commonsSrc, /<div class="cm-sc-img">\$\{(?:file|it)\.content\}<\/div>/)
    const connectorsSrc = fs.readFileSync(path.join(dir, 'pages', 'connectors.js'), 'utf8')
    assert.doesNotMatch(connectorsSrc, /\$\{row\.owner\}/)
    const calendarSrc = fs.readFileSync(path.join(dir, 'calendar.js'), 'utf8')
    assert.doesNotMatch(calendarSrc, /for "\$\{query\}"/)
})

test('inline media cards offer reveal only when the artifact has a local path', async () => {
    const { artifactCard } = await import('./chat.js')
    for (const name of ['preview.mp4', 'preview.png']) {
        const path = `/project/Example & "test"/${name}`
        const escaped = `/project/Example &amp; &quot;test&quot;/${name}`
        const withPath = artifactCard({ name, path }, false)
        assert.ok(withPath.includes(`data-artifact-path="${escaped}"`))
        assert.ok(withPath.includes(`data-act="reveal-local-path" aria-label="Reveal in file manager" data-tip="Reveal in file manager" data-arg="${escaped}"`))
        assert.doesNotMatch(artifactCard({ name }, false), /data-artifact-path|reveal-local-path/)
    }
    assert.match(artifactCard({ name: 'preview.html', path: '/project/preview.html' }, false), /data-artifact-path="\/project\/preview\.html"/)
    assert.match(artifactCard({ name: 'notes.md', path: '/project/notes.md' }, false), /data-artifact-path="\/project\/notes\.md"/)
})
