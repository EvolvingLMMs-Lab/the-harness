import { test } from 'node:test'
import assert from 'node:assert/strict'

globalThis.location = globalThis.location || { search: '' }
const { participantLabel, renderTasksHtml } = await import('./tasks.js')
const { agent } = await import('./api.js')
const commons = await import('./commons.js')
const { setLanguage } = await import('./i18n.js')

const app = { identity: { id: 'ada', name: 'Ada' }, identities: [{ id: 'ada', name: 'Ada' }, { id: 'bo', name: 'Bo' }] }

// A page that is only drawn: what is in it is read as text.
function page(t) {
    const root = { children: [], querySelector: () => null }
    const saved = globalThis.document
    globalThis.document = { documentElement: { dataset: {} }, querySelector: (s) => s === '.pg-commons' ? root : null, activeElement: null }
    t.after(() => { globalThis.document = saved })
    setLanguage('en')
    return root
}

test('participants are called by their names', (t) => {
    page(t)
    assert.deepEqual(['owner', 'agent', 'app', 'harness:bo', 'harness:gone', 'mail:eve'].map((by) => participantLabel(app, by)),
        ['You', 'Ada', 'App', 'Bo', 'gone', 'mail:eve'])
})

test('a task shows its text, who created and claimed it, and its state, and only what can be claimed has the button', (t) => {
    page(t)
    const row = { id: '/App/tasks/9', text: '<b>x</b>', state: 'open', by: 'harness:bo', claimed_by: null, appeared: null, claimable: true }
    const html = renderTasksHtml(app, [row, { ...row, id: '/App/tasks/8', state: 'claimed', claimed_by: 'owner', claimable: false }], String)
    const [, open, claimed] = html.split('<article')
    assert.ok(open.includes('&lt;b&gt;x&lt;/b&gt;') && open.includes('>Bo<') && open.includes('>Open<'))
    assert.match(open, /data-act="task-claim" data-arg="\/App\/tasks\/9"/)
    assert.ok(claimed.includes('Bo → You') && claimed.includes('>Claimed<') && !claimed.includes('task-claim'))
    assert.ok(renderTasksHtml(app, [], String).includes('No tasks'))
})

test('the tasks and the showcase of the page come from the world of the identity it is on', async (t) => {
    const root = page(t)
    const asked = []
    t.mock.method(agent, 'tasks', async (identity) => {
        asked.push(identity)
        return { tasks: [{ id: '/App/tasks/9', text: 'water', state: 'open', by: 'owner' }] }
    })
    await commons.open(app, 'tasks')
    assert.deepEqual(asked, ['ada'])
    assert.ok(root.innerHTML.includes('water'))
    let work = { id: '/App/showcase/1', title: 'Rain', name: 'rain.md', kind: 'markdown', by: 'harness:bo', state: 'published', comment_count: 1, created: 1 }
    t.mock.method(agent, 'showcase', async (_identity, id) => id
        ? { item: { ...work, content: 'It rains.', comments: [{ by: 'owner', text: '<i>nice</i>', time: 1, state: 'received' }] } } : { items: [work] })
    await commons.open(app, 'showcase')
    assert.ok(root.innerHTML.includes('Bo · rain.md') && root.innerHTML.includes('<b>You</b>') && root.innerHTML.includes('&lt;i&gt;nice&lt;/i&gt;'))
    assert.match(root.innerHTML, /class="cm-sc-say" data-work="\/App\/showcase\/1"/)
    assert.ok(!root.innerHTML.includes('showcase-remove'), 'only who published a work removes it')
    work = { ...work, by: 'owner' }
    await commons.refresh(app)
    assert.ok(root.innerHTML.includes('showcase-remove'))
    work = { ...work, by: 'agent', state: 'not published', reason: 'too large' }
    await commons.refresh(app)
    assert.ok(root.innerHTML.includes('Not published · too large') && !root.innerHTML.includes('cm-sc-say'))
})
