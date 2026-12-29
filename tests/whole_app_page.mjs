// The whole app on a host that a *_browser test holds: what it does there is `steps`, which end in PASS or in what is wrong.
// The whole app on a host with J, who is open first, and Mika. The host tells of a change of what the partners wear, on which the page reads the list of them again.
export const wholeApp = (steps) => `<!doctype html><html lang="en"><meta charset="utf-8"><link rel="stylesheet" href="/tokens.css"><link rel="stylesheet" href="/app.css"><link rel="stylesheet" href="/unified_shell.css">
<div class="boot"></div>
<script type="module">
const $ = (s) => document.querySelector(s)
const finish = (said) => { said = said.replaceAll('\\n', ' '); document.body.insertAdjacentHTML('beforeend', '<output id="result"></output>'); $('#result').textContent = said } // the app draws its own body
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
    '/api/agent/commons': () => ({ rooms: [] }),
    '/api/agent/steps': () => ({ works: [], before: null }),
    '/api/agent/chat': (q) => { host.chats.push(q.get('identity')); return { chat: 'main', meta: {}, records: [{ seq: 1, event: 'reply', time: 1, text: 'hello from ' + q.get('identity') }], has_more: false, oldest_seq: 1, busy: false, stopping: false, waiting: [] } },
}
// This browser draws no frame, with which it would tell of sizes: they are looked at by the clock.
window.ResizeObserver = class {
    constructor(told) { this.told = told; this.sizes = new Map(); this.clock = setInterval(() => this.look(), 40) }
    observe(node) { this.sizes.set(node, '') }
    unobserve(node) { this.sizes.delete(node) }
    disconnect() { this.sizes.clear(); clearInterval(this.clock) }
    look() {
        const changed = [...this.sizes].filter(([node, was]) => was !== node.clientWidth + 'x' + node.clientHeight).map(([target]) => ({ target, contentRect: target.getBoundingClientRect() }))
        for (const { target } of changed) this.sizes.set(target, target.clientWidth + 'x' + target.clientHeight)
        if (changed.length) this.told(changed, this)
    }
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
