// Updating all packages: how far it is, what became of each, and those that failed again.
import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} }
globalThis.sessionStorage ??= { getItem: () => null, setItem() {} }
globalThis.document ??= { documentElement: {}, querySelector: () => null, querySelectorAll: () => [], addEventListener() {} }
const { setLanguage } = await import('./i18n.js')
const { last, updateAll, updateHtml, updateText, updating, watch } = await import('./package_updates.js')
setLanguage('en')

let broken = ['mail'], asked = []
globalThis.fetch = async (_url, { body }) => {
    const [name] = JSON.parse(body).names, failed = broken.includes(name)
    asked.push(name)
    return new Response(JSON.stringify(failed ? { error: 'no network' } : { packages: [], updated: name === 'browser' ? [name] : [], problems: [] }), { status: failed ? 502 : 200, headers: { 'Content-Type': 'application/json' } })
}

test('each is updated by itself, and it says how far it is and what became of them', async () => {
    const said = []
    let gone = 0
    watch((one) => { said.push(updateText(one)) })
    watch(() => { gone++; return false })
    const going = updateAll(['browser', 'mail', 'workspace'])
    assert.ok(updating())
    assert.equal(await updateAll(['browser']), updating()) // one at a time
    await going
    assert.deepEqual(asked, ['browser', 'mail', 'workspace'])
    assert.deepEqual(said, ['Updating 1 of 3 · browser', 'Updating 2 of 3 · mail', 'Updating 3 of 3 · workspace', '1 updated, 1 up to date, 1 failed'])
    assert.equal(gone, 1) // a page that is gone is told no more
    assert.equal(updating(), null)
    const html = updateHtml(last(), '<button>again</button>')
    assert.match(html, /role="alert".*<button>again<\/button><ul><li><b>mail<\/b> no network<\/li><\/ul>/)
    broken = []
    await updateAll(last().failed.map((one) => one.name))
    assert.equal(updateText(last()), '1 up to date')
    assert.doesNotMatch(updateHtml(last(), '<button>'), /<button>|alert/)
    setLanguage('zh')
    try { assert.equal(updateText(last()), '1 个已是最新') } finally { setLanguage('en') }
})
