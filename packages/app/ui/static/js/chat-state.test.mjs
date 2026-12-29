import test from 'node:test'
import assert from 'node:assert/strict'
if (!globalThis.navigator) Object.defineProperty(globalThis, 'navigator', { value: { language: 'en' } })
globalThis.document ??= { documentElement: { lang: 'en' } }
const { setLanguage, when } = await import('./i18n.js')
const { chatBarState } = await import('./chat-state.js')
test('a paused identity keeps the current chat activity and suppresses idle presence', () => {
    setLanguage('en')
    for (const [flag, cls, label] of [['stopping', 'stopping', 'stopping'], ['busy', 'busy', 'Working']]) {
        const state = chatBarState({ paused: true, [flag]: true, presence: 'at work' })
        assert.match(state.text, /^‖ Paused/)
        assert.ok(state.text.includes(label))
        assert.equal(state.kind, cls)
    }
    assert.deepEqual(chatBarState({ paused: true, presence: 'at work' }), { text: '‖ Paused', kind: '' })
    assert.deepEqual(chatBarState({ presence: 'at work' }), { text: 'at work', kind: 'presence' })
})
test('why the agent takes nothing or the model does not execute has a name', () => {
    setLanguage('en')
    assert.equal(chatBarState({ state: 'running', presence: 'at work' }).text, 'at work')
    for (const [state, name] of [['no model', '● No model'], ['out of quota', '● Out of quota'], ['paused', '‖ Paused']]) {
        assert.deepEqual(chatBarState({ state, presence: 'at work' }), { text: name, kind: '' })
    }
    assert.equal(chatBarState({ state: 'running', problem: { error: 'no connection' } }).text, '● Model error')
    assert.equal(chatBarState({ state: 'running', problem: { error: 'no connection' }, busy: true }).text, '● Working')
    const until = Date.now() / 1000 + 60
    assert.equal(chatBarState({ state: 'plan limit', problem: { error: 'limit', until } }).text, `● Plan limit reached · resets ${when(until)}`)
})
