// Focused regression tests for legacy hidden shell cleanup, access.js skill problem
// reporting, update banner/restart restoration, global settings decoupling, and mentions.js.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const staticDir = path.resolve(__dirname, '..')
const readStatic = (rel) => fs.readFileSync(path.join(staticDir, rel), 'utf8')

const updBox = { hidden: true, innerHTML: '' }
if (!globalThis.location) globalThis.location = { search: '', origin: 'http://localhost', href: 'http://localhost/' }
if (!globalThis.navigator) Object.defineProperty(globalThis, 'navigator', { value: { language: 'en', platform: 'Win32' }, configurable: true })
if (!globalThis.localStorage) {
    const store = new Map()
    globalThis.localStorage = {
        getItem: (k) => (store.has(k) ? store.get(k) : null),
        setItem: (k, v) => { store.set(k, String(v)) },
        removeItem: (k) => { store.delete(k) },
    }
}
globalThis.window = globalThis
globalThis.document = {
    documentElement: { lang: 'en', dataset: { theme: 'dark' } },
    body: {},
    createElement: () => ({}),
    querySelector: (sel) => (sel === '.pg-upd' ? updBox : null),
    querySelectorAll: () => [],
    addEventListener() {},
}

const { setLanguage, GLOBAL_SECTIONS, sectionName } = await import('./i18n.js')
const accessPage = await import('./pages/access.js')
const aboutPage = await import('./pages/about.js')
const rulesPage = await import('./pages/rules.js')
const { countBusyChatsAcrossPartners } = await import('./pages/model.js')
const update = await import('./update.js')
const { resolveInitialRoute, resolvePulseIdentity } = await import('./shell_logic.js')
const settings = await import('./settings.js')
const { matchMentionTrigger, highlightMentionsHtml } = await import('./mentions.js')

test('pages/access distinguishes s.problem (failed badge + error detail) from s.on === false (global off) in EN and ZH', async (t) => {
    t.after(() => setLanguage('en'))
    const snap = {
        identity: 'helper',
        access: { mode: 'all', mcp: { allow: [], deny: [] }, skills: { allow: [], deny: [] }, capabilities: {} },
        catalog: { modes: [{ value: 'all', en: 'Inherit global', zh: '默认继承全局' }], capabilities: [] },
        mcp_servers: [],
        learned_skills: [],
        capabilities: {},
        global_skills: [
            { name: 'broken-skill', on: true, package: 'pkg-a', problem: 'Missing SKILL.md frontmatter' },
            { name: 'disabled-skill', on: false, package: 'pkg-b' },
            { name: 'both-skill', on: false, package: 'pkg-c', problem: 'Syntax error in tool.py' },
            { name: 'healthy-skill', on: true, package: 'pkg-d' },
        ],
    }

    for (const [locale, probMark, offMark, offSub] of [
        ['en', 'problem', 'global off', 'off globally'],
        ['zh', '异常', '全局关闭', '全局已关闭'],
    ]) {
        setLanguage(locale)
        const html = await accessPage.draw({
            id: 'helper',
            name: 'Helper',
            app: { identities: [{ id: 'helper', name: 'Helper' }] },
            get: async () => snap,
        })

        // Only the 1 healthy skill counts as granted out of 4 global skills
        assert.match(html, /\(1\/4\)/, `${locale}: broken skills must not count as granted`)

        // Extract each skill row by its unique data-name attribute
        const rows = html.split('<div class="li">').slice(1)
        const rowFor = (name) => rows.find((r) => r.includes(`data-name="${name}"`)) || ''

        const broken = rowFor('broken-skill')
        assert.ok(broken.includes(`class="ev ev-failed">${probMark}<`), `${locale}: broken-skill must show failed badge`)
        assert.ok(broken.includes('Missing SKILL.md frontmatter'), `${locale}: broken-skill must show real problem text`)
        assert.equal(broken.includes(offMark), false, `${locale}: broken-skill must NOT be labeled global off`)
        assert.equal(broken.includes(offSub), false, `${locale}: broken-skill subtitle must NOT say off globally`)
        assert.match(broken, /disabled aria-disabled="true"/)

        const disabled = rowFor('disabled-skill')
        assert.ok(disabled.includes(`class="ev ev-off">${offMark}<`), `${locale}: disabled-skill must show global off badge`)
        assert.ok(disabled.includes(offSub), `${locale}: disabled-skill subtitle must show off globally`)
        assert.equal(disabled.includes(`class="ev ev-failed"`), false, `${locale}: disabled-skill must NOT show failed badge`)
        assert.match(disabled, /disabled aria-disabled="true"/)

        const both = rowFor('both-skill')
        assert.ok(both.includes(`class="ev ev-failed">${probMark}<`), `${locale}: both-skill must show failed badge`)
        assert.ok(both.includes(`class="ev ev-off">${offMark}<`), `${locale}: both-skill must also show global off badge`)
        assert.ok(both.includes('Syntax error in tool.py'), `${locale}: both-skill must keep real problem text`)

        const healthy = rowFor('healthy-skill')
        assert.equal(healthy.includes('disabled aria-disabled="true"'), false)
        assert.equal(healthy.includes('class="ev '), false)
    }
})

test('update.js renders shell-level banner with More menu copy and preserves unified pages on restart', (t) => {
    t.after(() => {
        setLanguage('en')
        update.__setUpdateStateForTest({ state: null })
    })

    // Shell-level .pg-upd sits directly in .app above .app-body (never trapped in hidden Workspace .pg-foot)
    const appJs = readStatic('js/app.js')
    const updIdx = appJs.indexOf('<div class="pg-upd" hidden></div>')
    const bodyIdx = appJs.indexOf('<div class="app-body">')
    assert.ok(updIdx > 0 && bodyIdx > updIdx, '.pg-upd must mount at shell level above .app-body')
    assert.doesNotMatch(readStatic('js/sidebar.js'), /class="pg-upd"/, 'sidebar.js must not mount .pg-upd inside Workspace sidebar')

    setLanguage('en')
    update.__setUpdateStateForTest({
        state: { installer: 'desktop', shell: { phase: 'ready', version: '1.2.3', os: 'macos' } },
    })
    update.draw({})
    assert.equal(updBox.hidden, false)
    assert.match(updBox.innerHTML, /Restart to update to 1\.2\.3/)
    assert.match(updBox.innerHTML, /Move to More menu/)
    assert.doesNotMatch(updBox.innerHTML, /identity menu/i)

    // Restart targets across every unified page
    assert.deepEqual(update.restartTarget({ shell: { page: 'messages' }, view: 'messages', chat: 'main' }), { chat: '', view: 'messages' })
    assert.deepEqual(update.restartTarget({ shell: { page: 'moments' }, view: 'moments', chat: 'main' }), { chat: '', view: 'moments' })
    assert.deepEqual(update.restartTarget({ shell: { page: 'calendar' }, view: 'calendar', chat: 'main' }), { chat: '', view: 'calendar' })
    assert.deepEqual(update.restartTarget({ shell: { page: 'customize', tab: 'modules' }, view: 'customizations', chat: 'main' }), { chat: '', view: 'customize:modules' })
    assert.deepEqual(update.restartTarget({ shell: { page: 'customize', tab: 'profile' }, view: 'customizations', section: 'profile', chat: 'main' }), { chat: '', view: 'customize:profile' })
    assert.deepEqual(update.restartTarget({ shell: { page: 'messages' }, view: 'messages', section: 'model', chat: 'main' }), { chat: '', view: 'settings:model' })
    assert.deepEqual(update.restartTarget({ shell: { page: 'work' }, view: 'chat', chat: 'chat-42', isDraft: () => false }), { chat: 'chat-42', view: '' })

    // Startup restoration honors explicit unified view even when update.py attaches fallback chat=main
    assert.deepEqual(resolveInitialRoute('messages', 'main'), { page: 'messages', tab: null, settings: null, chat: 'main' })
    assert.deepEqual(resolveInitialRoute('moments', 'main'), { page: 'moments', tab: null, settings: null, chat: 'main' })
    assert.deepEqual(resolveInitialRoute('calendar', 'main'), { page: 'calendar', tab: null, settings: null, chat: 'main' })
    assert.deepEqual(resolveInitialRoute('customize:modules', 'main'), { page: 'customize', tab: 'modules', settings: null, chat: 'main' })
    assert.deepEqual(resolveInitialRoute('customize:appearance', 'main'), { page: 'customize', tab: 'appearance', settings: null, chat: 'main' })
    assert.deepEqual(resolveInitialRoute('settings:packages', 'main'), { page: 'customize', tab: 'modules', settings: null, chat: 'main' })
    assert.deepEqual(resolveInitialRoute('settings:general', ''), { page: 'messages', tab: null, settings: 'general', chat: null })
    assert.deepEqual(resolveInitialRoute('', 'chat-42'), { page: 'work', tab: null, settings: null, chat: 'chat-42' })
    assert.deepEqual(resolveInitialRoute('', ''), { page: 'messages', tab: null, settings: null, chat: null })
})

test('cleaned shell removes legacy hidden chrome, unifies Inbox & Packages, fixes palette/follow/setGeneral, and preserves mentions', async () => {
    // 1. Mentions helpers work independently of deleted commons.js
    assert.deepEqual(matchMentionTrigger('hello @ali', 10), { start: 6, end: 10, query: 'ali' })
    assert.equal(matchMentionTrigger('email@domain', 12), null)
    const highlighted = highlightMentionsHtml('<p>Hi @alice and <code>@bob</code></p><pre>@charlie</pre>')
    assert.ok(highlighted.includes('<span class="cm-mention">@alice</span>'))
    assert.ok(highlighted.includes('<code>@bob</code>'))
    assert.ok(highlighted.includes('<pre>@charlie</pre>'))

    // 2. Deleted dead files stay gone
    for (const rel of ['js/commons.js', 'js/optimize.js', 'js/pages/packages.js']) {
        assert.equal(fs.existsSync(path.join(staticDir, rel)), false, `${rel} must stay deleted`)
    }

    // 3. settings.open(app, 'packages') redirects cleanly to Customize › Modules & Extensions
    const calls = []
    await settings.open({
        identities: [],
        openCustomizations: (tab, opts) => { calls.push([tab, opts]); return 'ok' },
    }, 'packages')
    assert.deepEqual(calls, [['modules', {}]])

    // 4. unified_shell.js does not key global modules per partner ID
    const shellJs = readStatic('js/unified_shell.js')
    assert.match(shellJs, /tab === 'modules'\s*\?\s*'global:modules'/)
    assert.match(shellJs, /mountedKey !== 'global:modules'/)

    // 5. app.js unifies approvals-next, routes setGeneral through saveSetting, and populates Command Palette
    const appJs = readStatic('js/app.js')
    assert.match(appJs, /on\('approvals-next',\s*\(\) => app\.shell\?\.inbox\?\.\(\)\)/)
    assert.doesNotMatch(appJs, /sidebar\.openInbox|openCommons|pg-commons|function idMenu/)
    assert.match(appJs, /async function setGeneral\(key, value\)\s*\{\s*const r = await app\.saveSetting\('general', key, value\)/)
    assert.ok(GLOBAL_SECTIONS.some(([id]) => id === 'account'), 'GLOBAL_SECTIONS must include account (My Profile)')
    assert.equal(sectionName('account'), 'My Profile')
    assert.match(appJs, /openCustomizations\('appearance'\)/)
    assert.match(appJs, /openCustomizations\('modules'\)/)
    assert.match(appJs, /IDENTITY_SECTIONS\.map\(/)

    // 6. resolvePulseIdentity never freezes when active identity is null or retired
    assert.equal(resolvePulseIdentity({ id: 'a', moved: false }, [{ id: 'a' }, { id: 'b' }]), 'a')
    assert.equal(resolvePulseIdentity({ id: 'a', moved: true }, [{ id: 'a', moved: true }, { id: 'b', moved: false }]), 'b')
    assert.equal(resolvePulseIdentity({ id: null }, [{ id: 'b', moved: false }]), 'b')
    assert.equal(resolvePulseIdentity({ id: null }, [{ id: 'a', moved: true }]), null)
    assert.equal(resolvePulseIdentity(null, []), null)

    // 7. Global Settings pages (model, about, rules) are decoupled from arbitrary single-partner state
    const lifeQueries = []
    const busySummary = await countBusyChatsAcrossPartners({
        app: {
            identity: { id: 'idle-bot', moved: false },
            identities: [
                { id: 'idle-bot', moved: false },
                { id: 'worker-1', moved: false },
                { id: 'worker-2', moved: false },
                { id: 'retired-bot', moved: true },
            ],
        },
        get: async (_url, params) => {
            lifeQueries.push(params.identity)
            if (params.identity === 'worker-1') return { busy: ['main', 'c2'] }
            if (params.identity === 'worker-2') return { busy: ['main'] }
            return { busy: [] }
        },
    })
    assert.deepEqual(lifeQueries, ['idle-bot', 'worker-1', 'worker-2'])
    assert.deepEqual(busySummary, { busyChats: 3, busyPartners: 2 })
    assert.deepEqual(await countBusyChatsAcrossPartners({ app: { identity: { id: null }, identities: [] }, get: async () => { throw new Error('should not fetch') } }), { busyChats: 0, busyPartners: 0 })

    // about.js calls /api/app/about with zero identity argument even when app.identity is null
    const aboutCalls = []
    globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({ starred: false }), text: async () => '{"starred":false}' })
    await aboutPage.draw({
        app: { identity: { id: null } },
        get: async (p, params) => { aboutCalls.push([p, params]); return { version: '1.0.0' } },
        setting: () => '',
        group: () => '',
    })
    assert.deepEqual(aboutCalls, [['/api/app/about', undefined]])

    // rules.js handles 0 partners without passing identity=undefined
    const rulesCalls = []
    await rulesPage.draw({
        id: '',
        app: { identity: { id: null } },
        get: async (p, params) => { rulesCalls.push([p, params]); return { files: [{ scope: 'global', name: 'AGENTS.md', exists: true, text: '' }] } },
        setting: () => '',
    })
    assert.deepEqual(rulesCalls, [['/api/app/rules', {}]])

    // 8. Obsolete hidden-chrome CSS selectors are gone from unified_shell.css & app.css
    const shellCss = readStatic('unified_shell.css')
    assert.doesNotMatch(shellCss, /\.inbox-btn|\.pg-nav \.commons|\.pg-foot :is\(\.pg-me,\.set\)/)
    const appCss = readStatic('app.css')
    assert.doesNotMatch(appCss, /\.dlg\.opt-dlg|\.opt-trig|\.pg-ic\.inbox-btn|\.pg-me\b/)
})
