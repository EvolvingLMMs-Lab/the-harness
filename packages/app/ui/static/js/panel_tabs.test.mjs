import test from 'node:test'
import assert from 'node:assert/strict'
import { createTabStore, browserHostLabel, fileTabLabel, normalizeTabPath } from './panel_tabs.js'
import { icon } from './icons.js'

test('browser tabs allocate globally unique WebView-safe IDs and support multi-open', () => {
    const store = createTabStore()
    const a = store.openTab('chat-1', { kind: 'browser', url: 'https://github.com/EvolvingLMMs-Lab/the-harness' })
    const b = store.openTab('chat-1', { kind: 'browser', url: 'http://localhost:3000/app' })
    const c = store.openTab('chat-2', { kind: 'browser', url: 'https://example.com' })

    assert.equal(a.created, true)
    assert.equal(b.created, true)
    assert.equal(c.created, true)
    assert.notEqual(a.tab.id, b.tab.id)
    assert.notEqual(b.tab.id, c.tab.id)
    assert.match(a.tab.id, /^[A-Za-z0-9_-]+$/)
    assert.equal(store.getChat('chat-1').items.length, 2)
    assert.equal(store.activeTab('chat-1').id, b.tab.id)
    assert.equal(store.findTabAcrossChats(c.tab.id).chat, 'chat-2')
})

test('browser reuseBlank fills an empty tab and reuseExisting focuses existing browser tab', () => {
    const store = createTabStore()
    const blank = store.openTab('chat-1', { kind: 'browser' })
    const filled = store.openTab('chat-1', { kind: 'browser', url: 'https://openai.com', reuseBlank: true })
    assert.equal(filled.created, false)
    assert.equal(filled.tab.id, blank.tab.id)
    assert.equal(filled.tab.data.url, 'https://openai.com')

    store.openTab('chat-1', { kind: 'changes' })
    const backToBr = store.openTab('chat-1', { kind: 'browser', reuseExisting: true })
    assert.equal(backToBr.created, false)
    assert.equal(backToBr.tab.id, blank.tab.id)
    assert.equal(store.activeTab('chat-1').id, blank.tab.id)
})

test('file and artifact tabs deduplicate by path/name while allowing multiple distinct files', () => {
    const store = createTabStore()
    const f1 = store.openTab('chat-1', { kind: 'file', path: './src/a.js', targetLine: 10 })
    const f2 = store.openTab('chat-1', { kind: 'file', path: 'src\\b.js' })
    const f1Again = store.openTab('chat-1', { kind: 'file', path: 'src/a.js', targetLine: 42 })
    const art = store.openTab('chat-1', { kind: 'artifact', name: 'implementation_plan.md' })

    assert.equal(f1.created, true)
    assert.equal(f2.created, true)
    assert.equal(f1Again.created, false)
    assert.equal(f1Again.tab.id, f1.tab.id)
    assert.equal(f1Again.tab.data.targetLine, 42)
    assert.equal(art.created, true)
    assert.equal(store.getChat('chat-1').items.length, 3)
})

test('returning to overview preserves tabs; closing activates neighbor or returns to overview', () => {
    const store = createTabStore()
    const t1 = store.openTab('chat-1', { kind: 'browser', url: 'https://a.test' }).tab
    const t2 = store.openTab('chat-1', { kind: 'changes' }).tab
    const t3 = store.openTab('chat-1', { kind: 'file', path: 'README.md' }).tab

    store.activate('chat-1', null)
    assert.equal(store.activeTab('chat-1'), null)
    assert.equal(store.getChat('chat-1').items.length, 3)

    store.activate('chat-1', t2.id)
    const c1 = store.closeTab('chat-1', t2.id)
    assert.equal(c1.closed.id, t2.id)
    assert.equal(c1.nextActiveId, t3.id)

    const c2 = store.closeTab('chat-1', t3.id)
    assert.equal(c2.nextActiveId, t1.id)

    const c3 = store.closeTab('chat-1', t1.id)
    assert.equal(c3.nextActiveId, null)
    assert.equal(store.getChat('chat-1').items.length, 0)
})

test('closeOtherTabs and closeAllTabs return closed tabs for native WebView cleanup', () => {
    const store = createTabStore()
    const b1 = store.openTab('chat-1', { kind: 'browser', url: 'https://a.test' }).tab
    const b2 = store.openTab('chat-1', { kind: 'browser', url: 'https://b.test' }).tab
    const ch = store.openTab('chat-1', { kind: 'changes' }).tab

    const others = store.closeOtherTabs('chat-1', b2.id)
    assert.deepEqual(others.closed.map((t) => t.id), [b1.id, ch.id])
    assert.equal(store.getChat('chat-1').items.length, 1)
    assert.equal(store.activeTab('chat-1').id, b2.id)

    const all = store.closeAllTabs('chat-1')
    assert.deepEqual(all.closed.map((t) => t.id), [b2.id])
    assert.equal(store.activeTab('chat-1'), null)
})

test('label helpers produce compact domain and filename strings', () => {
    assert.equal(browserHostLabel('https://www.github.com/EvolvingLMMs-Lab/the-harness'), 'github.com')
    assert.equal(browserHostLabel('http://localhost:8780/chat'), 'localhost:8780')
    assert.equal(browserHostLabel(''), '')
    assert.equal(normalizeTabPath('./packages\\app/panel.js'), 'packages/app/panel.js')
    assert.equal(fileTabLabel('packages/app/ui/static/js/panel.js'), 'panel.js')
})

test('all workbench tab bar icons exist in icons.js with non-empty SVG paths', () => {
    for (const name of ['home', 'plus', 'close', 'browser', 'file', 'files', 'changes', 'timeline']) {
        const svg = icon(name, 14)
        const match = svg.match(/<path d="([^"]+)"/)
        assert.ok(match && match[1].trim().length > 0, `missing SVG path for workbench icon "${name}"`)
    }
})

test('newtab opens launcher tab and replaces itself in-place when user picks a view or URL', () => {
    const store = createTabStore()
    const b1 = store.openTab('chat-1', { kind: 'browser', url: 'https://a.test' }).tab
    const tl = store.openTab('chat-1', { kind: 'timeline' }).tab
    const nt = store.openTab('chat-1', { kind: 'newtab' }).tab

    assert.equal(nt.kind, 'newtab')
    assert.equal(store.getChat('chat-1').items.length, 3)

    // Picking browser from a newtab creates a fresh browser tab in-place rather than jumping to b1
    const b2 = store.openTab('chat-1', { kind: 'browser', reuseExisting: true }).tab
    assert.equal(b2.kind, 'browser')
    assert.notEqual(b2.id, b1.id)
    assert.deepEqual(store.getChat('chat-1').items.map((t) => t.id), [b1.id, tl.id, b2.id])

    // Opening another newtab and picking an already-open singleton cleans up the placeholder newtab
    const nt2 = store.openTab('chat-1', { kind: 'newtab' }).tab
    assert.equal(store.getChat('chat-1').items.length, 4)
    const focused = store.openTab('chat-1', { kind: 'timeline' })
    assert.equal(focused.created, false)
    assert.equal(focused.tab.id, tl.id)
    assert.equal(store.activeTab('chat-1').id, tl.id)
    assert.equal(store.getChat('chat-1').items.some((t) => t.id === nt2.id), false)

    // Opening a newtab and picking a new file replaces the newtab in-place
    store.openTab('chat-1', { kind: 'newtab' })
    const f = store.openTab('chat-1', { kind: 'file', path: 'README.md' }).tab
    assert.equal(store.getChat('chat-1').items.length, 4)
    assert.equal(store.getChat('chat-1').items[3].id, f.id)
})
