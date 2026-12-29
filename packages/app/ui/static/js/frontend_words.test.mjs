// What the app says is what the terminal chat and the command line say, in every case of tests/frontend_cases.json
// (tests/test_frontend_words.py holds them to the same file), and in both languages.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.localStorage ??= { getItem: () => null, setItem: () => {} }
const node = { classList: { add() {}, remove() {}, toggle() {} }, append() {}, setAttribute() {}, addEventListener() {}, style: {}, dataset: {} }
globalThis.document ??= { documentElement: { lang: 'en' }, body: node, createElement: () => ({ ...node }), addEventListener() {}, querySelector: () => null, querySelectorAll: () => [] }
globalThis.window ??= { addEventListener() {} }

const { setLanguage } = await import('./i18n.js')
const text = await import('./agent_text.js')
const { channelState, lifeState, messagesText } = await import('./chat-state.js')
const { contentOf } = await import('./content.js')
const consent = await import('./consent.js')
const { quotaLimit, quotaText } = await import('./settings_logic.js')
const { participantLabel, stateLabel } = await import('./tasks.js')
const workspaces = await import('./workspaces.js')

const cases = JSON.parse(readFileSync(new URL('../../../../../tests/frontend_cases.json', import.meta.url), 'utf8'))
const APP = { identity: { id: 'ada', name: 'Ada' }, identities: [{ id: 'ada', name: 'Ada' }, { id: 'bo', name: 'Bo' }] }
const typed = (value) => { const limit = quotaLimit(value); return limit === null ? 'none' : limit === undefined ? 'wrong' : limit }
// How each kind of case is said here. The tone of a result is a colour, not a word.
const SAID = {
    judgment: text.judgmentText, value: text.valueText, call: text.callText, rewrites: text.rewritesText,
    result: (given) => { const said = text.resultText(given); if (said) delete said.tone; return said },
    life: lifeState, channel: channelState, messages: messagesText, participant: (by) => participantLabel(APP, by),
    cost: consent.cost, always: consent.alwaysText, program: consent.programText, exact: consent.exact, where: consent.whereText,
    rule: (rule) => ({ on: consent.allowed(rule), text: consent.whoMay(rule) }),
    workspace: workspaces.stateOf, command: workspaces.became, task: stateLabel,
    quota: quotaText, 'typed quota': typed, content: contentOf,
    step: text.stepText, 'step words': text.stepWords, work: text.workText, took: text.tookText,
    'short number': text.shortNumber, tokens: text.tokensText, used: text.usedText, context: text.contextText,
    // What a program does has one name, on the page of the behavior tree and among the steps.
    does: (path, program) => { const { verb } = text.stepText({ path, program, arguments: {} }), [{ name }] = text.callsText({ kind: 'call', path, program }); assert.equal(name, verb); return name },
}

test('every kind of case is said here', () => assert.deepEqual(Object.keys(cases).sort(), Object.keys(SAID).sort()))
for (const [kind, rows] of Object.entries(cases)) {
    test(`${kind}: as in the terminal chat and the command line`, (t) => {
        t.after(() => setLanguage('en'))
        for (const language of ['en', 'zh']) {
            setLanguage(language)
            for (const row of rows) if (language in row) assert.deepEqual(SAID[kind](...row.given), row[language], `${language} ${JSON.stringify(row.given)}`)
        }
    })
}
