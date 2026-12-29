import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.document ??= { documentElement: { lang: 'en' }, querySelector: () => null, querySelectorAll: () => [] }

const { rows, settled, toAsk, withGiven, workHtml } = await import('./steps.js')
const { setLanguage } = await import('./i18n.js')
setLanguage('en')

const step = (name, more = {}) => ({ step: name, path: '/App/terminal', program: 'execute', arguments: { command: `c ${name}` }, state: 'done', exit_code: 0, ...more })
const work = (number, steps, more = {}) => ({ work: number, time: number * 10, ended: number * 10 + 5, state: 'done', steps, ...more })
const said = { step: '1.9', path: '/App/chat', program: 'send', state: 'done', said: '/App/chat/harness:@user/2' }

test('what is over is closed, what goes on is open, and what the person opened or closed stays so', () => {
    const over = work(1, [step('1.0')]), goesOn = work(2, [step('2.0')], { state: 'in progress', ended: null })
    assert.match(workHtml(over), /aria-expanded="false".*Worked for 5s · Ran 1</)
    assert.doesNotMatch(workHtml(over), /data-step/)
    assert.match(workHtml(goesOn), /aria-expanded="true".*In progress.*data-step="2.0"/)
    assert.match(workHtml(over, new Map([['work 1', true]])), /data-step="1.0"/)
    assert.doesNotMatch(workHtml(goesOn, new Map([['work 2', false]])), /data-step/)
})

test('there is no row where nothing was done, but one where it was stopped or failed', () => {
    const shown = (one) => rows([one], new Map()).map((row) => row.html({}))
    assert.deepEqual(shown(work(1, [])), [])
    assert.deepEqual(shown(work(1, [said])), []) // it only said something
    assert.match(shown(work(1, [], { state: 'stopped' }))[0], /<b>Stopped<\/b>/)
    assert.match(shown(work(1, [said], { state: 'failed', reason: 'no <line>' }))[0], /class="pe work failed".*<b>Failed<\/b>.*no &lt;line&gt;/)
    assert.match(shown(work(1, [], { state: 'interrupted' }))[0], /Interrupted/)
})

test('a step says what it was about and why it failed, and opened what came of it', () => {
    const wrong = step('1.0', { state: 'failed', exit_code: 2, reason: 'no <such> file', arguments: { command: 'ls <x>' } })
    const html = (known, more = {}) => workHtml(work(1, [wrong]), new Map(Object.entries({ 'work 1': true, ...(known && { 'step 1.0': known }), ...more })))
    assert.match(html(), /class="did failed".*<code>ls &lt;x&gt;<\/code>.*Exit 2 · no &lt;such&gt; file/)
    assert.doesNotMatch(html(), /did-more/)
    assert.match(html({}), /did-more"><p><span class="spin">/)
    assert.match(html({ problem: 'gone' }), /c-failed">gone</)
    const lines = Array.from({ length: 30 }, (_, n) => `line ${n}`).join('\n'), long = html({ ...wrong, output: lines, record: {} })
    assert.match(long, /line 18\nline 19/) // the end of what a command put out
    assert.doesNotMatch(long, /line 17\n/)
    assert.match(long, /All 30 lines/)
    assert.match(html({ ...wrong, output: lines, record: {} }, { 'whole 1.0': true }), /line 0\n/)
    assert.match(long, /data-act="step-copy" data-arg="1.0"/)

    const refused = step('1.0', { path: '/none.md', program: 'read', arguments: {}, files: [{ path: 'C:/w/none.md', name: 'none.md' }], state: 'failed', exit_code: null, reason: "no object '/none.md'", why: 'no file' })
    const opened = workHtml(work(1, [refused]), new Map([['work 1', true], ['step 1.0', { ...refused, record: {} }]]))
    assert.match(opened, /did-o">File does not exist</)
    assert.doesNotMatch(opened, /no object/) // that is in the raw record
    assert.doesNotMatch(opened, /open-file/) // there is none to open
})

test('a file is opened by its name, with what became of it, and nothing takes the place of what changed in it', () => {
    const files = [{ path: 'C:\\w\\a "b".md', name: 'a "b".md', change: 'created' }], edit = step('1.0', { path: '/', program: 'write', arguments: { text: 'x' }, files })
    const html = workHtml(work(1, [edit]), new Map([['work 1', true], ['step 1.0', { ...edit, record: {} }]]))
    assert.match(html, /data-act="open-file" data-path="C:\\w\\a &quot;b&quot;\.md"/)
    assert.match(html, /<small>Create<\/small>/)
    assert.doesNotMatch(html, /<pre/)
})

test('how many tokens were used is beside the time, and opened what they were and the context of the last request', () => {
    const used = { input_tokens: 12000, cached_tokens: 9800, output_tokens: 430, context_tokens: 76000, context_window: 200000, context_share: 0.38 }, opened = new Map([['work 1', true]])
    assert.match(workHtml(work(1, [step('1.0')], { used })), /Worked for 5s · 12\.4k tokens · Ran 1</)
    assert.doesNotMatch(workHtml(work(1, [step('1.0')], { used })), /work-used/)
    const html = workHtml(work(1, [step('1.0')], { used }), opened)
    assert.match(html, /data-step="1.0".*<dt>Tokens in total<\/dt><dd>Input 12k · of which cached 9.8k · Output 430<\/dd>.*<dt>Context at the end<\/dt><dd>76k \/ 200k · 38%<\/dd>/)
    assert.doesNotMatch(workHtml(work(1, [step('1.0')]), opened), /work-used|token/) // nobody said it
    const goesOn = workHtml(work(1, [step('1.0')], { state: 'in progress', ended: null, used: { context_tokens: 5000 } }))
    assert.match(goesOn, /<dt>Context at the end<\/dt><dd>5k tokens</)
    assert.doesNotMatch(goesOn, /in total/)
})

test('of very many steps the last ones are drawn first', () => {
    const many = work(1, Array.from({ length: 2500 }, (_, n) => step(`1.${n}`))), count = (html) => html.match(/data-step="1\./g).length
    assert.equal(count(workHtml(many, new Map([['work 1', true]]))), 100)
    assert.match(workHtml(many, new Map([['work 1', true]])), /data-act="work-all" data-arg="1"[^>]*>2400 earlier steps/)
    assert.equal(count(workHtml(many, new Map([['work 1', true], ['all 1', true]]))), 2500)
})

test('only what can have changed is asked for, and put in its place', () => {
    const waits = step('2.1', { state: 'in progress' })
    const works = [work(1, [step('1.0')]), work(2, [step('2.0'), waits, step('2.2')], { state: 'in progress', ended: null }), work(5, [step('6.0')])]
    assert.deepEqual(toAsk([]), { record: 1 })
    assert.deepEqual(toAsk([works[0], works[2]]), { record: 7 })
    const asks = work(5, [step('6.0', { state: 'waiting' })]) // it is over, and yet the command can be allowed
    assert.deepEqual([works[0], works[1], asks].map(settled), [true, false, false])
    assert.deepEqual(toAsk([works[0], asks]), { record: 5 })
    const asked = toAsk(works)
    assert.deepEqual(asked, { record: 2, work: 2, after: '2.0' })
    const now = withGiven(works, [{ ...work(2, [step('2.1'), step('2.2'), step('8.0')]), after: '2.0' }], asked)
    assert.deepEqual(now.map((one) => [one.work, one.steps.map((each) => each.step)]), [[1, ['1.0']], [2, ['2.0', '2.1', '2.2', '8.0']]]) // 5 was not given: it is no more
    assert.equal(now[1].state, 'done')
    assert.deepEqual(withGiven(works.slice(1), [works[0]], {}).map((one) => one.work), [1, 2, 5]) // earlier ones
})
