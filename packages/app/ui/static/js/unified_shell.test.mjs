import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const {
    SHELL_PAGES,
    MAX_UNREAD_MOMENT_AUTHORS,
    sortAndFilterThreads,
    lastMessagePreview,
    computeUnreadMessagesCount,
    getUnreadMomentAuthors,
    filterMomentsByAuthor,
    filterAgentPickerItems,
    pageByShortcutKey,
} = await import('./shell_logic.js')

const readText = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8')

test('SHELL_PAGES defines 5 pure peer pages mapped to Ctrl+1..5', () => {
    assert.deepEqual(SHELL_PAGES.map((p) => p.id), ['messages', 'work', 'calendar', 'customize', 'moments'])
    assert.equal(pageByShortcutKey('1'), 'messages')
    assert.equal(pageByShortcutKey('5'), 'moments')
    assert.equal(pageByShortcutKey('9'), null)
})

test('sortAndFilterThreads pins first, sorts by updated_ts, and filters by draft/preview/title', () => {
    const threads = [
        { id: 'dm:a', title: 'Alpha', preview: 'hello', updated_ts: 100, pinned: false, unread: 2, muted: false },
        { id: 'dm:b', title: 'Beta', preview: 'world', updated_ts: 50, pinned: true, unread: 3, muted: true },
        { id: 'room:lounge', title: '#lounge', preview: 'chat', updated_ts: 200, pinned: false, unread: 1, muted: false },
    ]
    const sorted = sortAndFilterThreads(threads, { 'dm:a': 'draft note' }, '')
    assert.deepEqual(sorted.map((t) => t.id), ['dm:b', 'room:lounge', 'dm:a'])
    assert.deepEqual(lastMessagePreview(threads[0], 'draft note'), { prefix: '[草稿]', prefixKind: 'draft', text: 'draft note' })
    assert.equal(lastMessagePreview(threads[1]).prefixKind, 'muted_unread')
    assert.equal(computeUnreadMessagesCount(threads), 3) // muted dm:b excluded from total badge
    assert.deepEqual(sortAndFilterThreads(threads, { 'dm:a': 'draft note' }, 'draft').map((t) => t.id), ['dm:a'])
})

test('getUnreadMomentAuthors caps at 5, skips owner, and clears per author watermark', () => {
    const posts = [
        { id: 'm1', author_id: 'owner', author_name: 'Owner' },
        { id: 'm2', author_id: 'neon', author_name: 'Neon' },
        { id: 'm3', author_id: 'neon', author_name: 'Neon' },
        { id: 'm4', author_id: 'fable', author_name: 'Fable' },
        { id: 'm5', author_id: 'carbon', author_name: 'Carbon' },
        { id: 'm6', author_id: 'astra', author_name: 'Astra' },
        { id: 'm7', author_id: 'opus', author_name: 'Opus' },
        { id: 'm8', author_id: 'grok', author_name: 'Grok' },
    ]
    const unread = getUnreadMomentAuthors(posts, { fable: 'm4' })
    assert.equal(unread.length, MAX_UNREAD_MOMENT_AUTHORS)
    assert.deepEqual(unread.map((u) => u.author_id), ['neon', 'carbon', 'astra', 'opus', 'grok'])
    assert.deepEqual(filterMomentsByAuthor(posts, 'neon').map((p) => p.id), ['m2', 'm3'])
})

test('filterAgentPickerItems supports specials and scales cleanly to 25+ agents', () => {
    const ids = Array.from({ length: 25 }, (_, i) => ({ id: `bot-${i}`, name: `Bot ${i}`, moved: i === 24 }))
    const all = filterAgentPickerItems(ids, { includeAll: true, includeMe: true })
    assert.equal(all.specials.length, 2)
    assert.equal(all.agents.length, 24) // retired bot-24 excluded
    const hit = filterAgentPickerItems(ids, { query: 'bot-17', includeAll: true, includeMe: true })
    assert.equal(hit.specials.length, 0)
    assert.deepEqual(hit.agents.map((a) => a.id), ['bot-17'])
})

test('v2 shell CSS and JS enforce 60px rail, L1 flat / L2 rounded, stream-only Moments, World Objects tab, and zero model picker in Messages', () => {
    const css = readText('../unified_shell.css')
    const shellSrc = readText('./unified_shell.js')
    const custSrc = readText('./customizations.js')
    const apiSrc = readText('./api.js')

    assert.match(css, /--rail-w:\s*60px/, 'left navigation rail must be locked to 60px')
    assert.match(css, /\.mom-stream[\s\S]*?max-width:\s*600px/, 'Moments stream must center at 600px')
    assert.match(css, /border-radius:\s*0/, 'L1 left column must stay flat with border-radius: 0')
    assert.match(shellSrc, /ev\.altKey[\s\S]*?'a'/, 'Alt+A must toggle active AgentPicker')
    assert.doesNotMatch(shellSrc, /model-select|composer-model/, 'Messages page must not render a model selector')
    assert.match(custSrc, /\['world',\s*'世界物件',\s*'World Objects',\s*'world'\]/, 'Customize must include declarative World Objects tab')
    assert.match(custSrc, /agent\.worldV2\(/, 'World Objects tab must read live /api/agent/world_v2')
    assert.match(custSrc, /agent\.worldV2Act\(id,\s*'invoke'/, 'World Objects tab must invoke live actions via POST /api/agent/world_v2')
    assert.match(apiSrc, /worldV2:\s*\(/, 'api.js must export agent.worldV2')
    assert.match(apiSrc, /worldV2Act:\s*\(/, 'api.js must export agent.worldV2Act')
})
