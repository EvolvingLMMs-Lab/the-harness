import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))

function installMemoryStorage() {
    const store = new Map()
    globalThis.localStorage = {
        getItem: (k) => (store.has(k) ? store.get(k) : null),
        setItem: (k, v) => { store.set(String(k), String(v)) },
        removeItem: (k) => { store.delete(String(k)) },
        clear: () => { store.clear() },
    }
    return store
}

test('perIdentity persists and restores last selected chat per bot without leaking across bots', async () => {
    installMemoryStorage()
    const mod = await import('./prefs.js')
    assert.equal(typeof mod.perIdentity, 'function', 'prefs.js must export perIdentity')
    assert.equal(typeof mod.resolveRestoredChat, 'function', 'prefs.js must export resolveRestoredChat')

    const lastChats = mod.perIdentity('identity.lastChat')
    assert.equal(lastChats.get('bot-a'), null)

    lastChats.set('bot-a', 'chat-alpha')
    lastChats.set('bot-b', 'chat-beta')
    assert.equal(lastChats.get('bot-a'), 'chat-alpha')
    assert.equal(lastChats.get('bot-b'), 'chat-beta')

    // Updating one bot leaves other bots untouched
    lastChats.set('bot-a', 'chat-alpha-2')
    assert.equal(lastChats.get('bot-a'), 'chat-alpha-2')
    assert.equal(lastChats.get('bot-b'), 'chat-beta')

    // Clearing removes only that bot
    lastChats.set('bot-a', null)
    assert.equal(lastChats.get('bot-a'), null)
    assert.equal(lastChats.get('bot-b'), 'chat-beta')
})

test('resolveRestoredChat ignores drafts and falls back to main when saved chat is deleted or archived', async () => {
    installMemoryStorage()
    const { resolveRestoredChat } = await import('./prefs.js')

    assert.equal(resolveRestoredChat(null, null), 'main')
    assert.equal(resolveRestoredChat('', null), 'main')
    assert.equal(resolveRestoredChat('__draft__', null), 'main')
    assert.equal(resolveRestoredChat('chat-1', null), 'chat-1')

    const activeChats = [
        { chat: 'main', kind: 'main', archived: false },
        { chat: 'chat-1', kind: 'new', archived: false },
        { chat: 'chat-archived', kind: 'new', archived: true },
    ]
    assert.equal(resolveRestoredChat('chat-1', activeChats), 'chat-1')
    assert.equal(resolveRestoredChat('chat-missing', activeChats), 'main')
    assert.equal(resolveRestoredChat('chat-archived', activeChats), 'main')
    assert.equal(resolveRestoredChat('__draft__', activeChats), 'main')
})

test('app.js saves per-bot active chat and restores it on bot switch and reload', () => {
    const appJs = fs.readFileSync(path.join(__dirname, 'app.js'), 'utf8')
    assert.match(appJs, /perIdentity\('identity\.lastChat'\)/, 'app.js must track per-identity last selected chat')
    const useFn = appJs.slice(appJs.indexOf('async function useIdentity('), appJs.indexOf('app.switchIdentity = useIdentity'))
    assert.doesNotMatch(useFn, /openChat\('main'\)\s*\n\s*slow\(/, 'useIdentity must not hardcode openChat(\'main\') on every bot switch')
    assert.match(useFn, /resolveRestoredChat\(/, 'useIdentity must resolve the saved chat for the target identity')
    assert.match(useFn, /const listTask = refreshList\(\)[\s\S]*const chatTask = openChat\(/, 'useIdentity must keep refreshList and openChat in parallel')
})
