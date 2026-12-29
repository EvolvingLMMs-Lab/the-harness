// What a person decides on: a request is seen with what it is, each thing to press is one kind of the host's entrance, and nothing is said to
// have entered that has not.
import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.location ??= { search: '' }
// The layer of the dialogs: what is in it is read as text, and its buttons are pressed by their attribute.
const layer = {
    html: '', buttons: {}, open: false, firstElementChild: null,
    classList: { contains: () => layer.open, add: () => { layer.open = true }, remove: () => { layer.open = false } },
    set innerHTML(html) {
        layer.html = html
        const node = (name) => (layer.buttons[name] ??= { focus() {}, addEventListener(_, run) { this.press = () => run({ preventDefault() {} }) }, getAttribute: () => null, setAttribute() {},
            removeAttribute() {}, value: '', textContent: '', dataset: { remove: name.match(/\d+/)?.[0] } })
        layer.buttons = {}
        layer.firstElementChild = html && { isConnected: true, classList: { add() {} }, focus() {}, setAttribute() {}, querySelectorAll: (s) => (s === '[data-remove]' ? [...html.matchAll(/data-remove="\d+"/g)].map((m) => node(m[0])) : []),
            querySelector: (s) => (html.includes(s.replace(/^[[.]|\]$/g, '')) || s === 'form' || s === 'input' ? node(s) : null) }
    },
}
globalThis.document = { documentElement: {}, activeElement: null, contains: () => false, querySelector: (s) => (s === '.pg-layer' ? layer : null), querySelectorAll: () => [],
    createElement: () => ({ dataset: {}, setAttribute() {}, removeAttribute() {}, append() {}, remove() {} }), body: { append() {} } }

const { agent } = await import('./api.js')
const { wireActions, closeDialog } = await import('./ui.js')
const { renderFeed } = await import('./chat.js')
const { withAsks, unreadTotal } = await import('./talk_logic.js')
const consent = await import('./consent.js')
const { setLanguage } = await import('./i18n.js')
setLanguage('en')

const T = '/App/terminal', PAPERS = `${T}/C:%2Fpapers`, FAR = `${T}/ssh:%2F%2Fada@far%2Fsrv`
const ME = { platform: 'harness', account: '@user' }, BO = { platform: 'harness', account: 'bo' }
const HERE = { here: true, folder: null }, THERE = { here: false, folder: '/srv', machine: 'ada@far', port: 22 }
const ask = (number, more = {}) => ({ object: T, number, program: 'execute', arguments: { command: `c${number}` }, where: HERE, by: { id: '7', path: '/Agent' }, time: number, ...more })
const over = (number, state, more = {}) => ({ ...ask(number), state, answered_by: ME, answered: number + 100, command: null, ...more })
const object = (path, where, who = 'nobody', consenting = [ME]) => ({ object: path, consenting, programs: { execute: who, read: 'anyone' }, where })
const shown = (more = {}) => ({ requests: [], answered: [], held: [], not_entered: [], objects: [object(T, HERE), object(PAPERS, { here: true, folder: 'C:\\papers' }), object(FAR, THERE)], ...more })
const app = { identity: { id: 'ada', name: 'Ada' }, identities: [{ id: 'ada', name: 'Ada' }, { id: 'bo', name: 'Bo' }], chat: 'main', workspaceName: () => 'papers' }

let click = null
wireActions({ addEventListener: (_, run) => { click = run }, contains: () => true })
consent.actions(app)
// Presses what is drawn with `act` in the row of a request.
function press(act, one, id = 'ada', arg = undefined) {
    const row = { dataset: { ask: consent.keyOf(one), identity: id } }
    const node = { dataset: { act, arg }, attrs: {}, getAttribute: (n) => node.attrs[n], setAttribute: (n, v) => { node.attrs[n] = v }, removeAttribute: (n) => { delete node.attrs[n] }, closest: (s) => (s === '[data-act]' ? node : row) }
    click({ target: node, preventDefault() {} })
    return new Promise((done) => setTimeout(done, 5))
}
// The host: what it has, and what it was sent.
async function host(t, given, answer = { entered: true, waits: false, reason: null }) {
    const sent = []
    t.mock.method(agent, 'consent', async () => given)
    t.mock.method(agent, 'decide', async (identity, path, kind, content) => { sent.push([identity, path, kind, content]); return { ok: true, data: { ...given, ...answer } } })
    await consent.read('ada')
    return sent
}
const html = (path = null) => consent.rows('ada', 'Ada', path).map((row) => row.html)

test('a request shows the whole command, where it is executed, and who requests it, with three answers', async (t) => {
    await host(t, shown({ requests: [ask(1, { arguments: { command: 'echo "<b>"\nrm x', seconds: 9 }, where: { here: true, folder: '/a <b>' } }), ask(2, { by: { id: '9', path: '/tool' } })] }))
    const [first, second] = html()
    assert.ok(first.includes('echo &quot;&lt;b&gt;&quot;\nrm x</pre>') && first.includes('/a &lt;b&gt; · 9 s') && first.includes('Ada · '))
    assert.ok(second.includes('Work directory') && second.includes('/tool · '))
    assert.deepEqual([...first.matchAll(/data-act="([^"]+)"/g)].map((m) => m[1]), ['ask-once', 'ask-always', 'ask-refuse'])
})

test('what the model asks itself is answered by one of the options it gives', async (t) => {
    const options = [['a"1', 'Allow'], ['s', 'Allow <all>'], ['n', 'Reject']].map(([optionId, name], n) => ({ optionId, name, kind: ['allow_once', 'allow_always', 'reject_once'][n] }))
    const one = ask(4, { program: 'model_asks', arguments: { command: 'Edit files', kind: 'edit', paths: ['/x/a.txt'] }, options }), given = shown({ requests: [ask(3), one] })
    const sent = await host(t, given)
    const [command, permission] = html()
    assert.ok(command.includes('Run command') && !command.includes('ask-choose'))
    assert.ok(permission.includes('Permission request') && permission.includes('Edit files\n/x/a.txt</pre>') && permission.includes('>Allow &lt;all&gt;</button>') && !permission.includes('ask-cost'))
    assert.deepEqual([...permission.matchAll(/data-act="([^"]+)" data-arg="([^"]+)"/g)].map((m) => m.slice(1)), [['ask-choose', 'a&quot;1'], ['ask-choose', 's'], ['ask-choose', 'n']])
    await press('ask-choose', one, 'ada', 's')
    assert.deepEqual(sent, [['ada', T, 'choose', { request: 4, option: 's' }]])
    await host(t, { ...given, held: [{ object: T, kind: 'choose', content: { request: 4, option: 'n' } }] })
    assert.ok(html()[1].includes('Reject · Takes effect on resume'))
    await host(t, shown({ answered: [over(4, 'unanswered', { options, answered_by: null }), over(5, 'cancelled', { options, answered_by: null })] }))
    assert.ok(html()[0].includes('Nobody answered') && html()[1].includes('Cancelled'))
})

test('what is requested of a connection or of the App says what, with what, and where', async (t) => {
    const FAR_AWAY = '/App/far'
    const letter = ask(1, { object: FAR_AWAY, program: 'send_email', arguments: { to: 'a@b.c', text: 'one\ntwo' }, where: null })
    const install = ask(2, { object: '/App', program: 'install', arguments: { what: 'far' }, where: null })
    const inside = ask(3, { object: FAR_AWAY, of: `${FAR_AWAY}/private:lin`, program: 'chat/react', arguments: {}, where: null })
    const objects = [{ object: FAR_AWAY, title: 'Far <away>', consenting: [ME], programs: { send_email: 'nobody', 'chat/react': 'agent' } }, { object: '/App', consenting: [ME], programs: { install: 'nobody' } }]
    const sent = await host(t, shown({ requests: [letter, install, inside], objects }))
    const [first, second, third] = html()
    assert.ok(first.includes('send email') && first.includes('to: a@b.c\ntext: one\ntwo</pre>') && first.includes('Far &lt;away&gt;') && !first.includes('ask-cost'))
    assert.ok(second.includes('<span>Install</span>') && second.includes('ask-cost') && second.includes('runs on this computer'))
    assert.ok(third.includes('chat · react') && third.includes('Far &lt;away&gt; · private:lin') && !third.includes('<pre') && !third.includes('ask-always'))
    await press('ask-once', letter)
    const asked = press('ask-always', install)
    await new Promise((done) => setTimeout(done, 5))
    assert.ok(layer.html.includes('Always allow “Install”?'))
    layer.buttons['[data-yes]'].onclick()
    await asked
    assert.deepEqual(sent, [['ada', FAR_AWAY, 'allow once', { request: 1 }], ['ada', '/App', 'allow', { program: 'install', request: 2 }]])
    await host(t, shown({ answered: [{ ...letter, state: 'refused', answered: 9, answered_by: ME, command: null }], objects }))
    assert.ok(html()[0].includes('send email to: a@b.c'))
})

test('nothing in a command is left unseen', () => {
    assert.equal(consent.exact('a\u202eb\u001b[2J\u200bc\n\td'), 'a\\u202eb\\u001b[2J\\u200bc\n\td')
})

test('each answer is one kind of the host, once', async (t) => {
    const one = ask(3, { object: PAPERS }), sent = await host(t, shown({ requests: [one] }))
    await press('ask-once', one)
    await press('ask-refuse', one)
    assert.deepEqual(sent, [['ada', PAPERS, 'allow once', { request: 3 }], ['ada', PAPERS, 'refuse', { request: 3 }]])
    sent.length = 0
    await press('ask-always', one)
    assert.deepEqual(sent, [], 'it is confirmed first')
    layer.buttons['[data-no]'].onclick()
    await press('ask-always', one)
    layer.buttons['[data-yes]'].onclick()
    await new Promise((done) => setTimeout(done, 5))
    assert.deepEqual(sent, [['ada', PAPERS, 'allow', { program: 'execute', request: 3 }]], 'it is for this request too')
})

test('the place of the confirmation has the one sentence that holds there', async (t) => {
    const near = ask(1), far = ask(2, { object: FAR, where: THERE }), loop = ask(3, { where: { here: true, folder: '/srv', machine: 'ada@localhost' } })
    await host(t, shown({ requests: [near, far, loop] }))
    const costs = html().map((row) => row.match(/class="ask-cost">([^<]*)</)[1])
    const local = 'Once allowed, this command can do anything you can do on this computer.'
    assert.deepEqual(costs, [local, 'This command runs on ada@far and can change anything your account there can change.', local])
    const confirmed = []
    for (const one of [near, far]) {
        await press('ask-always', one)
        confirmed.push(layer.html.match(/<p class="say">([^<]*)</)[1])
        closeDialog()
    }
    assert.deepEqual(confirmed, ['The Agent will run commands here without asking you; they can do anything you can do on this computer.',
        'Commands run on ada@far and can change anything your account there can change.'])
    setLanguage('zh')
    t.after(() => setLanguage('en'))
    assert.deepEqual([consent.costOf(HERE), consent.costOf(HERE, true), consent.costOf(THERE)], ['同意之后，这条命令能做你在这台电脑上能做的任何事。',
        '之后 Agent 在这里执行命令不再问你；命令能做你在这台电脑上能做的任何事。', '这条命令在 ada@far 上执行，能动你在那台机器上的账号能动的一切。'])
})

test('who may is seen, allowed and withdrawn where the commands are executed', async (t) => {
    const sent = await host(t, shown({ objects: [object(T, HERE), object(PAPERS, HERE, 'agent')] }))
    assert.match(consent.pickHtml('ada', 'main'), /Ask first/)
    assert.match(consent.pickHtml('ada', PAPERS), /Always allow/)
    assert.equal(consent.pickHtml('ada', 'qq/1'), null)
    const items = (path) => Object.fromEntries(consent.ruleItems('ada', path, 'x').filter((one) => one.label).map((one) => [one.label, one]))
    await items(PAPERS)['Ask first'].run()
    items(T)['Ask first'].run()
    items(PAPERS)['Always allow'].run()
    assert.deepEqual(sent, [['ada', PAPERS, 'withdraw', { program: 'execute' }]], 'what is so already is not sent')
    items(T)['Always allow'].run()
    layer.buttons['[data-yes]'].onclick()
    await new Promise((done) => setTimeout(done, 5))
    assert.deepEqual(sent[1], ['ada', T, 'allow', { program: 'execute' }])
    assert.deepEqual(sent.length, 2)
})

test('whose consent counts is added and removed, and the reason of the host is shown', async (t) => {
    const sent = await host(t, shown({ objects: [object(T, HERE, 'nobody', [ME, { platform: 'mail', account: 'a@b' }])] }))
    const open = () => consent.ruleItems('ada', T, 'Work directory').find((one) => one.icon === 'users').run()
    open()
    assert.ok(layer.html.includes('>You<') && layer.html.includes('>mail:a@b<'))
    layer.buttons.input.value = 'Bo'
    layer.buttons.form.onsubmit({ preventDefault() {} })
    await new Promise((done) => setTimeout(done, 5))
    await layer.buttons['data-remove="1"'].press()
    await new Promise((done) => setTimeout(done, 5))
    assert.deepEqual(sent, [['ada', T, 'consenting', { add: [BO] }], ['ada', T, 'consenting', { remove: [{ platform: 'mail', account: 'a@b' }] }]])
    layer.buttons['data-remove="0"'].press()
    assert.match(layer.html, /Remove yourself\?/)
    closeDialog()
    await new Promise((done) => setTimeout(done, 5))
    assert.equal(sent.length, 2)

    await host(t, shown(), { entered: false, waits: false, reason: "'permit' of '/App/terminal': ValueError: one always stays" })
    open()
    const { '.res': said } = layer.buttons
    layer.buttons['data-remove="0"'].press()
    await new Promise((done) => setTimeout(done, 5))
    assert.equal(said.innerHTML, '<span class="c-failed">one always stays</span>')
    closeDialog()
    assert.deepEqual(['bo', 'mail:a@b', 'x: y', 'nobody'].map((text) => consent.participantOf(text, app.identities)), [BO, { platform: 'mail', account: 'a@b' }, null, null])
})

test('what was answered stays, with what became of it, but what is a step of the agent is shown only there', async (t) => {
    const done = { number: 4, state: 'ended', exit_code: 3, reason: null }
    await host(t, shown({ requests: [ask(9, { object: PAPERS })], answered: [over(1, 'refused'), over(2, 'allowed', { object: PAPERS, command: done }), over(3, 'allowed', { command: { ...done, state: 'started' } }), over(5, 'allowed')] }))
    const [refused, exited, running, gone, waits] = html()
    assert.match(refused, /Refused</)
    assert.match(exited, /cmdline failed[\s\S]*Allowed · Exit 3/)
    assert.match(running, /Allowed · Running/)
    assert.match(gone, /Allowed</)
    assert.match(waits, /ask-once/)
    const asks = consent.rows('ada', 'Ada', PAPERS)
    const feed = renderFeed([{ seq: 1, event: 'user', text: 'a', time: 50 }, { seq: 2, event: 'user', text: 'b', time: 500 }],
        { chat: PAPERS, name: 'Ada', asks })
    const kinds = (rows) => rows.map((row) => (row.match(/data-(?:seq|ask|work)="[^"]*"/) || [])[0])
    assert.deepEqual(kinds(feed), ['data-seq="1"', `data-ask="${PAPERS}#2"`, 'data-seq="2"', `data-ask="${PAPERS}#9"`])
    const requested = (number, state) => ({ step: `4.${number}`, path: PAPERS, program: 'request', arguments: { command: `c${number}` }, state, asked: `${PAPERS}#${number}` })
    const works = [{ work: 4, time: 60, ended: null, state: 'in progress', steps: [requested(2, 'done'), requested(9, 'waiting')] }]
    const once = renderFeed([{ seq: 1, event: 'user', text: 'a', time: 50 }, { seq: 2, event: 'user', text: 'b', time: 500 }], { chat: PAPERS, name: 'Ada', asks, works })
    assert.deepEqual(kinds(once), ['data-seq="1"', 'data-work="4"', 'data-seq="2"', `data-ask="${PAPERS}#9"`])
    assert.match(once[1], /c2[\s\S]*c9[\s\S]*Waiting for approval/)
    t.mock.method(agent, 'workspace', async (_id, path, { number }) => ({ command: { ...done, number, output: `out of ${path === PAPERS}` } }))
    await press('ask-toggle', over(2, 'allowed', { object: PAPERS }))
    assert.ok(html(PAPERS)[0].includes('<p>Ada → You · Work directory</p>'))
    assert.match(html(PAPERS)[0], /<pre tabindex="0">out of true<\/pre>/)
    await press('ask-toggle', over(2, 'allowed', { object: PAPERS }))
    assert.doesNotMatch(html(PAPERS)[0], /<pre/)
})

test('while the agent is stopped nothing is said to have entered', async (t) => {
    const one = ask(1), given = shown({ requests: [one, ask(2)], held: [{ object: T, kind: 'allow once', content: { request: 1 } }, { object: T, kind: 'allow', content: { program: 'execute' } }] })
    await host(t, given, { entered: false, waits: true, reason: 'the world is stopped' })
    const [first, second] = html()
    assert.match(first, /Allow once · Takes effect on resume/)
    assert.doesNotMatch(first, /data-act|Allowed/)
    assert.deepEqual([...second.matchAll(/data-act="([^"]+)"/g)].map((m) => m[1]), ['ask-once', 'ask-refuse'])
    assert.equal(consent.count('ada'), 1)
    assert.match(consent.pickHtml('ada', 'main'), /Ask first/)
    assert.equal(consent.ruleItems('ada', T, 'x')[2].sub, 'Takes effect on resume')
})

test('what was decided for a request while the agent was stopped says so, and why it did not enter', async (t) => {
    const allow = (request) => ({ object: T, kind: 'allow', content: { program: 'execute', request } })
    await host(t, shown({ requests: [ask(1), ask(2)], held: [allow(1)] }))
    assert.match(html()[0], /Always allow · Takes effect on resume/)
    assert.equal(consent.count('ada'), 1)
    const why = "'permit' of '/App/terminal': ValueError: the workspace is <gone>"
    await host(t, shown({ requests: [ask(1)], answered: [over(2, 'refused')], not_entered: [{ ...allow(1), reason: why, time: 5 }, { ...allow(2), reason: 'ValueError: it is refused', time: 6 }] }))
    const [refused, waits] = html()
    assert.match(waits, /<p class="c-failed">the workspace is &lt;gone&gt;<\/p>[\s\S]*data-act="ask-once"/)
    assert.match(refused, /Refused<[\s\S]*<p class="c-failed">it is refused<\/p>/)
})

test('the pulse has what moved read again, and counts what waits for those that are not on the page', async (t) => {
    const asked = []
    t.mock.method(agent, 'consent', async (id) => { asked.push(id); return shown({ requests: [ask(1)] }) })
    consent.pulse({ bo: ['x', 1], cy: ['x', 0] })
    assert.equal(consent.count('bo'), 1)
    consent.pulse({ bo: ['x', 1], cy: ['x', 0] })
    consent.want('cy')
    consent.want('cy')
    await new Promise((done) => setTimeout(done, 5))
    consent.pulse({ bo: ['x', 1], cy: ['y', 0] })
    assert.deepEqual(asked, ['bo', 'cy', 'cy'])
    // What waits is counted at the inbox of the rail, and Messages counts what is unread.
    assert.equal(unreadTotal([{ unread: 2, muted: true, asks: 1 }, { unread: 3, asks: 1 }]), 3)
})

test('what is requested stands by time among the messages of a conversation', () => {
    const say = (id, time) => ({ key: id, message: { id, time } }), one = (key, time) => ({ key, time })
    const keys = (more) => withAsks([say('a', 10), say('b', 20)], [one('x', 5), one('y', 15), one('z', Infinity)], more).map((row) => row.key)
    assert.deepEqual(keys(false), ['x', 'a', 'y', 'b', 'z'])
    assert.deepEqual(keys(true), ['a', 'y', 'b', 'z'])
})
