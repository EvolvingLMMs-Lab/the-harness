import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

// Minimal browser globals so UI modules import cleanly in Node.
globalThis.window = globalThis.window || { addEventListener() {}, removeEventListener() {} }
globalThis.location = globalThis.location || { href: 'http://localhost/', search: '', pathname: '/', origin: 'http://localhost' }
globalThis.history = globalThis.history || { replaceState() {} }
globalThis.localStorage = globalThis.localStorage || { getItem: () => null, setItem() {}, removeItem() {} }

const {
    buildContextMenuSpec,
    parseSafeExternalUrl,
    resolveInAppLinkUrl,
    parseMailtoAddress,
    formatQuoteText,
} = await import('./contextmenu.js')
const { findSelectableScope } = await import('./keys.js')

const ids = (spec) => spec.map((it) => (it === '-' ? '-' : it.id))
const byId = (spec, id) => spec.find((it) => it && it !== '-' && it.id === id)

// Assertions below check English action labels, independent of the OS locale.
globalThis.document ??= { documentElement: {} }
const { setLanguage } = await import('./i18n.js')
setLanguage('en')

test('terminal context menu follows T3 Code layout and toggles disabled state cleanly', () => {
    const noSel = buildContextMenuSpec({ terminal: { alive: true, hasSelection: false } })
    assert.deepEqual(ids(noSel), [
        'term-add-to-chat', 'term-copy', 'term-paste', '-',
        'term-select-all', 'term-clear', 'term-scroll-bottom',
    ])
    assert.equal(byId(noSel, 'term-add-to-chat').disabled, true)
    assert.equal(byId(noSel, 'term-copy').disabled, true)
    assert.equal(byId(noSel, 'term-paste').disabled, false)
    assert.equal(byId(noSel, 'term-clear').disabled, false)

    const withSel = buildContextMenuSpec({ terminal: { alive: true, hasSelection: true } })
    assert.equal(byId(withSel, 'term-add-to-chat').disabled, false)
    assert.equal(byId(withSel, 'term-copy').disabled, false)

    const dead = buildContextMenuSpec({ terminal: { alive: false, hasSelection: true } })
    assert.equal(byId(dead, 'term-paste').disabled, true)
    assert.equal(byId(dead, 'term-clear').disabled, true)
    assert.equal(byId(dead, 'term-copy').disabled, false)
})

test('editable context menu follows T3 Code / OpenCode Cut-Copy-Paste-SelectAll with accurate flags', () => {
    const empty = buildContextMenuSpec({
        editable: { readOnly: false, disabled: false, hasSelection: false, valueLength: 0 },
    })
    assert.deepEqual(ids(empty), ['edit-cut', 'edit-copy', 'edit-paste', 'edit-paste-plain', '-', 'edit-select-all'])
    assert.equal(byId(empty, 'edit-cut').disabled, true)
    assert.equal(byId(empty, 'edit-copy').disabled, true)
    assert.equal(byId(empty, 'edit-paste').disabled, false)
    assert.equal(byId(empty, 'edit-paste-plain').disabled, false)
    assert.equal(byId(empty, 'edit-select-all').disabled, true)

    const selected = buildContextMenuSpec({
        editable: { readOnly: false, disabled: false, hasSelection: true, valueLength: 12 },
    })
    assert.equal(byId(selected, 'edit-cut').disabled, false)
    assert.equal(byId(selected, 'edit-copy').disabled, false)
    assert.equal(byId(selected, 'edit-select-all').disabled, false)

    const ro = buildContextMenuSpec({
        editable: { readOnly: true, disabled: false, hasSelection: true, valueLength: 12 },
    })
    assert.equal(byId(ro, 'edit-cut').disabled, true)
    assert.equal(byId(ro, 'edit-copy').disabled, false)
    assert.equal(byId(ro, 'edit-paste').disabled, true)
    assert.equal(byId(ro, 'edit-paste-plain').disabled, true)
    assert.equal(byId(ro, 'edit-select-all').disabled, false)
})

test('links, images, selection, code blocks, and messages compose without duplicate separators', () => {
    const ext = buildContextMenuSpec({
        link: { href: 'https://example.com', external: true, mailto: null },
        selectionText: 'hello world',
        codeBlock: true,
        message: { seq: '4', role: 'assistant', hasText: true },
        inSelectableArea: true,
    })
    const list = ids(ext)
    assert.ok(list.includes('open-link-preview'))
    assert.ok(list.includes('open-link-external'))
    assert.ok(list.includes('copy-link'))
    assert.ok(list.includes('copy-selection'))
    assert.ok(list.includes('quote-selection'))
    assert.ok(list.includes('copy-code'))
    assert.ok(list.includes('msg-copy'))
    assert.ok(list.includes('msg-regen'))
    assert.ok(list.includes('select-all-scope'))
    assert.notEqual(list[0], '-')
    assert.notEqual(list[list.length - 1], '-')
    for (let i = 1; i < list.length; i++) {
        assert.notEqual(list[i] === '-' && list[i - 1] === '-', true, 'no consecutive separators')
    }

    const mail = buildContextMenuSpec({
        link: { href: 'mailto:dev@example.com', external: false, mailto: 'dev@example.com' },
    })
    assert.deepEqual(ids(mail), ['copy-email'])

    const userMsg = buildContextMenuSpec({
        image: { src: '/api/app/attachment?id=1', hasLightbox: true },
        message: { seq: '1', role: 'user', hasText: true },
        inSelectableArea: true,
    })
    assert.ok(ids(userMsg).includes('view-image'))
    assert.ok(ids(userMsg).includes('copy-image'))
    assert.ok(ids(userMsg).includes('msg-rewind'))
    assert.equal(ids(userMsg).includes('msg-regen'), false)

    // Lightbox image context menu offers Copy Image + Download Image and omits redundant View Image
    const lbImg = buildContextMenuSpec({
        image: { src: '/api/app/attachment?id=1', hasLightbox: false, inLightbox: true, downloadName: 'shot.png' },
    })
    assert.deepEqual(ids(lbImg), ['copy-image', 'download-image'])
})

test('file tree, inline files, file viewer, SSH, and diff cards expose the appropriate local actions', () => {
    const localDir = buildContextMenuSpec({
        fileRef: { path: 'src', fullPath: 'C:\\repo\\src', isDir: true, ssh: false, source: 'tree' },
    })
    assert.deepEqual(ids(localDir), ['mention-file', 'copy-path', 'open-vscode', 'open-folder'])

    const sshFile = buildContextMenuSpec({
        fileRef: { path: 'src/a.py', fullPath: '/srv/src/a.py', isDir: false, ssh: true, source: 'tree' },
    })
    assert.deepEqual(ids(sshFile), ['open-file', 'mention-file', 'copy-path'])

    for (const source of ['inline', 'tree', 'viewer', 'diff']) {
        const localFile = buildContextMenuSpec({
            fileRef: { path: 'app.js', fullPath: '/repo/app.js', ssh: false, source },
        })
        assert.ok(ids(localFile).includes('open-folder'), source)
    }

    const scopedFile = buildContextMenuSpec({
        fileRef: { path: './app.js', revealPath: './app.js', ssh: false, source: 'inline' },
    })
    assert.ok(ids(scopedFile).includes('open-folder'))
    assert.ok(!ids(scopedFile).includes('open-vscode'))

    const unresolvedFile = buildContextMenuSpec({
        fileRef: { path: 'app.js', ssh: false, source: 'inline' },
    })
    assert.ok(!ids(unresolvedFile).includes('open-folder'))

    const diffFile = buildContextMenuSpec({
        fileRef: { path: 'app.js', fullPath: 'C:\\repo\\app.js', isDir: false, ssh: false, source: 'diff' },
        diffPath: 'app.js',
        inSelectableArea: true,
    })
    assert.ok(ids(diffFile).includes('revert-diff'))
    assert.equal(byId(diffFile, 'revert-diff').danger, true)
    assert.ok(ids(diffFile).includes('select-all-scope'))

    // Blank UI chrome returns empty spec so WebView native menu is suppressed silently
    assert.deepEqual(buildContextMenuSpec({}), [])
})

test('artifact menus reveal local files and offer Copy Markdown only in the Markdown viewer', () => {
    const markdown = buildContextMenuSpec({
        artifact: { viewing: true, kind: 'markdown', path: '/local/art.md' },
        inSelectableArea: true,
    })
    assert.deepEqual(ids(markdown), ['artifact-copy', 'artifact-open-external', 'open-folder', '-', 'select-all-scope'])

    for (const kind of ['image', 'video']) {
        const media = buildContextMenuSpec({
            artifact: { viewing: true, kind, path: '/local/art' },
        })
        assert.deepEqual(ids(media), ['artifact-open-external', 'open-folder'], kind)
    }

    const html = buildContextMenuSpec({ artifact: { viewing: true, kind: 'html', path: '/local/art.html' } })
    assert.deepEqual(ids(html), ['artifact-copy', 'artifact-open-external', 'open-folder'])
    assert.equal(byId(html, 'artifact-copy').label, 'Copy HTML')

    const inline = buildContextMenuSpec({ artifact: { path: '/local/art.mp4' } })
    assert.deepEqual(ids(inline), ['open-folder'])
    assert.deepEqual(ids(buildContextMenuSpec({ artifact: { viewing: true, kind: 'video' } })), [])

    const fileInArtifact = buildContextMenuSpec({
        fileRef: { path: 'app.js', fullPath: '/repo/app.js', source: 'inline' },
        artifact: { viewing: true, kind: 'markdown', path: '/local/art.md' },
    })
    assert.equal(ids(fileInArtifact).filter((it) => it === 'open-folder').length, 1)
})

test('URL, mailto, and quote helpers handle edge cases safely', () => {
    assert.equal(parseSafeExternalUrl('https://example.com/a'), 'https://example.com/a')
    assert.equal(parseSafeExternalUrl('javascript:alert(1)'), null)
    assert.equal(parseSafeExternalUrl('mailto:a@b.com'), null)
    assert.equal(parseMailtoAddress('mailto:team%2Bdev@example.com'), 'team+dev@example.com')
    assert.equal(parseMailtoAddress('https://example.com'), null)
    assert.equal(formatQuoteText('line 1\nline 2'), '> line 1\n> line 2\n\n')
    assert.equal(formatQuoteText('npm test', { code: true }), '`npm test`')
    assert.equal(formatQuoteText('err 1\nerr 2', { code: true }), '```\nerr 1\nerr 2\n```\n')
})

test('findSelectableScope prefers tightest content container over outer feed', () => {
    const codeNode = {
        nodeType: 1,
        closest: (sel) => (sel === '.md pre code' ? { id: 'code' } : sel === '.pg-feed' ? { id: 'feed' } : null),
    }
    assert.deepEqual(findSelectableScope(codeNode), { id: 'code' })

    const textNode = {
        nodeType: 3,
        parentElement: {
            nodeType: 1,
            closest: (sel) => (sel === '.fv-body' ? { id: 'fv' } : null),
        },
    }
    assert.deepEqual(findSelectableScope(textNode), { id: 'fv' })

    const cmNode = {
        nodeType: 1,
        closest: (sel) => (sel === '.cm-feed' ? { id: 'cm-feed' } : null),
    }
    assert.deepEqual(findSelectableScope(cmNode), { id: 'cm-feed' })
})

test('Commons shared preview action requires a true marker and a server message ID', () => {
    const menu = row => ids(buildContextMenuSpec({ commonsMessage: row })).includes('cm-msg-preview')
    const shared = { room: 'lounge', id: 'm1', has_shared_artifact: true }
    assert.ok(menu(shared))
    for (const flag of [undefined, false, 1, 'true']) {
        assert.ok(!menu({ ...shared, has_shared_artifact: flag, target_ids: ['file:///private'] }))
    }
    for (const id of ['', 'pending:1', 'seq:1', 'file:///private']) assert.ok(!menu({ ...shared, id }))
})

test('commons room, shared file, and message context menus resolve cleanly with valid flags', () => {
    const customRoom = buildContextMenuSpec({
        commonsRoom: { id: 'design', title: 'Design', canDelete: true },
    })
    assert.deepEqual(ids(customRoom), ['cm-room-rename', 'cm-room-copy', '-', 'cm-room-delete'])
    assert.equal(byId(customRoom, 'cm-room-delete').danger, true)

    const defaultRoom = buildContextMenuSpec({
        commonsRoom: { id: 'lounge', title: 'Lounge', canDelete: false },
    })
    assert.deepEqual(ids(defaultRoom), ['cm-room-rename', 'cm-room-copy'])

    const textFile = buildContextMenuSpec({ commonsFile: { path: 'notes/plan.md', editable: true } })
    assert.deepEqual(ids(textFile), ['cm-file-open', 'cm-file-edit', 'cm-file-copy-path', '-', 'cm-file-delete'])
    assert.equal(byId(textFile, 'cm-file-delete').danger, true)

    const imgFile = buildContextMenuSpec({ commonsFile: { path: 'shots/ui.png', editable: false } })
    assert.deepEqual(ids(imgFile), ['cm-file-open', 'cm-file-copy-path', '-', 'cm-file-delete'])

    const peerMsg = buildContextMenuSpec({
        link: { href: 'https://example.com', external: true, canPreview: false },
        selectionText: 'selected phrase',
        codeBlock: true,
        commonsMessage: { room: 'lounge', id: 'm1', sender: 'fable', name: 'Fable', fromOwner: false, hasText: true },
        inSelectableArea: true,
    })
    const peerIds = ids(peerMsg)
    assert.equal(peerIds.includes('open-link-preview'), false)
    assert.ok(peerIds.includes('open-link-external'))
    assert.ok(peerIds.includes('copy-selection'))
    assert.ok(peerIds.includes('quote-selection'))
    assert.ok(peerIds.includes('copy-code'))
    assert.ok(peerIds.includes('cm-msg-reply'))
    assert.ok(peerIds.includes('cm-msg-copy'))
    assert.ok(peerIds.includes('cm-msg-mention'))
    assert.ok(peerIds.includes('cm-msg-delete'))
    assert.equal(byId(peerMsg, 'cm-msg-delete').danger, true)
    assert.ok(peerIds.includes('select-all-scope'))
    for (let i = 1; i < peerIds.length; i++) {
        assert.notEqual(peerIds[i] === '-' && peerIds[i - 1] === '-', true, 'no consecutive separators')
    }

    const ownerMsg = buildContextMenuSpec({
        commonsMessage: { room: 'lounge', id: 'm2', sender: 'owner', name: 'Owner', fromOwner: true, hasText: true },
    })
    assert.deepEqual(ids(ownerMsg), ['cm-msg-reply', 'cm-msg-copy', '-', 'cm-msg-delete'])
})

test('app.css enforces desktop selection hierarchy (chrome none, content text, themed ::selection)', () => {
    const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8')
    assert.match(css, /body\s*\{[^}]*user-select:\s*none/)
    assert.match(css, /::selection\s*\{[^}]*--ar-accent/)
    assert.match(css, /\.pg-feed \.md[\s\S]*?\.cm-feed \.md,\s*\.cm-msg-text[\s\S]*?user-select:\s*text/)
    assert.match(css, /\.pg-feed \.md-file[\s\S]*?user-select:\s*text/)
    assert.match(css, /\.pg-feed \.md \.cb-h[\s\S]*?\.pg-diff \.dl \.ln[\s\S]*?user-select:\s*none/)
})

test('every context menu item specifies a registered icon with a non-empty SVG path', async () => {
    const { icon } = await import('./icons.js')
    const scenarios = [
        { terminal: { alive: true, hasSelection: true } },
        { editable: { readOnly: false, disabled: false, hasSelection: true, valueLength: 10 } },
        { commonsRoom: { id: 'design', title: 'Design', canDelete: true } },
        { commonsFile: { path: 'notes/plan.md', editable: true } },
        { commonsMessage: { room: 'lounge', id: 'm1', sender: 'fable', name: 'Fable', fromOwner: false, hasText: true }, inSelectableArea: true },
        { link: { href: 'https://example.com', external: true }, inSelectableArea: true },
        { link: { href: 'mailto:a@b.com', mailto: 'a@b.com' } },
        { image: { src: '/a.png', hasLightbox: true } },
        { selectionText: 'hello', codeBlock: true, message: { seq: 1, role: 'assistant', hasText: true }, inSelectableArea: true },
        { message: { seq: 2, role: 'user', hasText: true }, inSelectableArea: true },
        { fileRef: { path: 'src/a.js', fullPath: '/repo/src/a.js', isDir: true, ssh: false, source: 'tree' }, diffPath: 'src/a.js' },
        { artifact: { viewing: true, kind: 'markdown', path: '/tmp/plan.md' }, inSelectableArea: true },
    ]
    for (const ctx of scenarios) {
        const items = buildContextMenuSpec(ctx).filter((x) => x !== '-')
        assert.ok(items.length > 0)
        for (const it of items) {
            assert.ok(typeof it.icon === 'string' && it.icon.length > 0, `menu item "${it.id}" is missing an icon`)
            const svg = icon(it.icon, 14)
            assert.doesNotMatch(svg, /<path d=""\/>/, `icon "${it.icon}" for "${it.id}" is not defined in icons.js`)
        }
    }
})

test('resolveInAppLinkUrl routes plain chat http(s) clicks to integrated browser and preserves escapes', () => {
    const mkAnchor = (href, { download = false, dataset = {}, inDialog = false } = {}) => ({
        dataset,
        hasAttribute: (name) => name === 'download' && download,
        getAttribute: (name) => (name === 'href' ? href : null),
        closest: (sel) => (sel === 'dialog' && inDialog ? {} : null),
    })
    const leftClick = { button: 0, defaultPrevented: false, metaKey: false, ctrlKey: false, shiftKey: false, altKey: false }

    // Plain left-click on PR / markdown / tool http(s) link in chat opens in-app
    assert.equal(
        resolveInAppLinkUrl(mkAnchor('https://github.com/org/repo/pull/320'), leftClick, { inChat: true }),
        'https://github.com/org/repo/pull/320',
    )
    assert.equal(
        resolveInAppLinkUrl(mkAnchor('http://localhost:3000/docs'), leftClick, { inChat: true }),
        'http://localhost:3000/docs',
    )

    // Non-http(s), anchors, relative paths, downloads, data-act, and explicit data-external opt-outs are ignored
    assert.equal(resolveInAppLinkUrl(mkAnchor('#'), leftClick, { inChat: true }), null)
    assert.equal(resolveInAppLinkUrl(mkAnchor('/api/app/attachment'), leftClick, { inChat: true }), null)
    assert.equal(resolveInAppLinkUrl(mkAnchor('mailto:test@example.com'), leftClick, { inChat: true }), null)
    assert.equal(resolveInAppLinkUrl(mkAnchor('javascript:alert(1)'), leftClick, { inChat: true }), null)
    assert.equal(resolveInAppLinkUrl(mkAnchor('https://example.com/a.zip', { download: true }), leftClick, { inChat: true }), null)
    assert.equal(resolveInAppLinkUrl(mkAnchor('https://example.com', { dataset: { act: 'custom' } }), leftClick, { inChat: true }), null)
    assert.equal(resolveInAppLinkUrl(mkAnchor('https://example.com', { dataset: { external: '1' } }), leftClick, { inChat: true }), null)

    // Modal dialogs (e.g. connector OAuth login) and non-chat views (settings/calendar) do not hijack links
    assert.equal(resolveInAppLinkUrl(mkAnchor('https://example.com/oauth', { inDialog: true }), leftClick, { inChat: true }), null)
    assert.equal(resolveInAppLinkUrl(mkAnchor('https://example.com'), leftClick, { inChat: false }), null)

    // Modifier clicks, middle/right clicks, and already-prevented events fall through
    assert.equal(resolveInAppLinkUrl(mkAnchor('https://example.com'), { ...leftClick, ctrlKey: true }, { inChat: true }), null)
    assert.equal(resolveInAppLinkUrl(mkAnchor('https://example.com'), { ...leftClick, metaKey: true }, { inChat: true }), null)
    assert.equal(resolveInAppLinkUrl(mkAnchor('https://example.com'), { ...leftClick, button: 1 }, { inChat: true }), null)
    assert.equal(resolveInAppLinkUrl(mkAnchor('https://example.com'), { ...leftClick, defaultPrevented: true }, { inChat: true }), null)
})
