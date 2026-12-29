// HARNESS_TEST_CHROME=/path/to/chrome node --test tests/partner_switch_browser.test.mjs
import assert from 'node:assert/strict'
import test from 'node:test'
import { inChromium, skip } from './chromium_page.mjs'

// The whole app on a host with J, who is open first, and Mika. The host tells of a change of what the partners wear, on which the page reads the list of them again.
const fixture = (steps) => `<!doctype html><html lang="en"><meta charset="utf-8"><link rel="stylesheet" href="/tokens.css"><link rel="stylesheet" href="/app.css"><link rel="stylesheet" href="/unified_shell.css">
<div class="boot"></div>
<script type="module">
const $ = (s) => document.querySelector(s)
const finish = (said) => { document.body.insertAdjacentHTML('beforeend', '<output id="result"></output>'); $('#result').textContent = said } // the app draws its own body
const check = (condition, message) => { if (!condition) throw new Error(message) }
const settle = (ms = 200) => new Promise((resolve) => setTimeout(resolve, ms))
const host = { current: 'j', partners: [{ id: 'j', name: 'J' }, { id: 'mika', name: 'Mika' }], stamp: 0, wear: 0, pulses: [], held: null, chats: [], lists: 0 }
const list = () => host.partners.map((one) => ({ ...one, current: one.id === host.current }))
const pulse = (id) => ({ token: String(host.stamp), accessories: String(host.wear), chats: { [id]: String(host.stamp) }, life: {}, consent: {} })
const happened = () => { host.stamp++; for (const go of host.pulses.splice(0)) go() }
const worn = () => { host.wear++; happened() }
// The next list is as it is now, and comes only when it is let go.
const hold = () => { let go; const gone = new Promise((resolve) => { go = resolve }); host.held = gone; return go }
const answers = {
    '/api/app/settings': () => ({ values: { general: { language: 'en' } }, schema: {} }),
    '/api/agent/presets': () => ({ persona: [] }),
    '/api/agent/identities': async () => { const now = list(), held = host.held; host.held = null; host.lists++; await held; return now },
    '/api/agent/identity': (q, said) => { host.current = said.id; return list() },
    '/api/agent/pulse': async (q) => { if (q.get('seen') === String(host.stamp)) await new Promise((resolve) => host.pulses.push(resolve)); return pulse(q.get('identity')) },
    '/api/agent/life': () => ({ busy: [], stopping: [] }),
    '/api/agent/chats': () => ({ chats: [{ chat: 'main', kind: 'main', title: 'Main conversation' }] }),
    '/api/agent/workspaces': () => ({ workspaces: [] }),
    '/api/agent/steps': (q) => ({ chat: q.get('chat'), works: [], before: null }),
    '/api/agent/commons': () => ({ rooms: [] }),
    '/api/agent/chat': (q) => { host.chats.push(q.get('identity')); return { chat: 'main', meta: {}, records: [{ seq: 1, event: 'reply', time: 1, text: 'hello from ' + q.get('identity') }], has_more: false, oldest_seq: 1, busy: false, stopping: false, waiting: [] } },
}
window.EventSource = class { addEventListener() {} close() {} }
window.fetch = async (path, init = {}) => {
    const at = new URL(path, location.href)
    return Response.json(await answers[at.pathname]?.(at.searchParams, init.body && JSON.parse(init.body)) ?? {})
}
const open = () => ({ partner: $('.us-agent-picker')?.innerText.trim().split('\\n').at(-1), said: $('.pg-feed')?.innerText.trim() })
const isOpen = (name, id, when) => { const now = open(); check(now.partner === name && now.said.includes('hello from ' + id), when + ': ' + JSON.stringify({ ...now, asked: host.chats, lists: host.lists })) }
const choose = async (id) => { $('.us-agent-picker').click(); $('[data-pick-id="' + id + '"]').click(); await settle() }
try {
    await import('/js/app.js')
    await settle(500)
    $('[data-rail-page="work"]').click()
    await settle()
    isOpen('J', 'j', 'at first')
    ${steps}
    finish('PASS')
} catch (err) { finish('FAIL: ' + err.message) }
</script>`

test('a list of the partners that was asked for before another one was chosen leaves the chosen one open', { skip }, async () => {
    assert.equal(await inChromium(fixture(`
        const go = hold()
        worn()
        await settle()
        check(host.lists === 2, 'the list is asked for: ' + host.lists)
        await choose('mika')
        go()
        await settle(500)
        happened()
        await settle(1500)
        isOpen('Mika', 'mika', 'the earlier list has come')
    `)), 'PASS')
})

test('a partner that is chosen in another window leaves the open one open', { skip }, async () => {
    assert.equal(await inChromium(fixture(`
        host.current = 'mika'
        worn()
        await settle(500)
        check(host.lists === 2, 'the list is read again: ' + host.lists)
        isOpen('J', 'j', 'the list was read')
    `)), 'PASS')
})

test('when the open partner is no longer there, the conversation of another is opened', { skip }, async () => {
    assert.equal(await inChromium(fixture(`
        host.partners.shift()
        host.current = 'mika'
        worn()
        await settle(500)
        happened()
        await settle(1500)
        isOpen('Mika', 'mika', 'J is gone')
    `)), 'PASS')
})
