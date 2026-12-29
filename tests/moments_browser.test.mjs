// HARNESS_TEST_CHROME=/path/to/chrome node --test tests/moments_browser.test.mjs
import assert from 'node:assert/strict'
import test from 'node:test'
import { inChromium, skip } from './chromium_page.mjs'

// Thirty posts of Ada and Bo in turn, one of the owner that Ada commented on, and a host that pages, filters and marks as the real one does.
const fixture = (steps) => `<!doctype html><html lang="en"><meta charset="utf-8">
<link rel="stylesheet" href="/tokens.css">
<link rel="stylesheet" href="/app.css">
<link rel="stylesheet" href="/moments.css">
<div class="app" data-view="moments" style="height:700px;display:flex"><div id="host" style="display:flex;flex:1"></div></div><output id="result">RUNNING</output>
<script type="module">
import { mountMoments } from '/js/moments.js'
import { prefs } from '/js/prefs.js'
import { setLanguage } from '/js/i18n.js'
const $ = (s) => document.querySelector(s)
const $$ = (s) => [...document.querySelectorAll(s)]
const check = (condition, message) => { if (!condition) throw new Error(message) }
const settle = () => new Promise((resolve) => setTimeout(resolve, 60))
try {
    setLanguage('en')
    const now = Date.now() / 1000, read = new Set(), marks = [], direct = []
    const all = Array.from({ length: 60 }, (_, i) => ({ id: 'p' + i, author_id: i % 2 ? 'ada' : 'bo', author_name: i % 2 ? 'Ada ' + 'of the very long name '.repeat(9) : 'Bo', text: 'post ' + i, created_at: now - 100 - i * 60, likes: [], comments: [] }))
    all.push({ id: 'mine', author_id: 'owner', author_name: 'Me', text: 'dinner', created_at: now - 90, likes: [], comments: [{ id: 'c', author_id: 'ada', author_name: 'Ada', text: 'where?', created_at: now - 80 }] })
    all.sort((a, b) => b.created_at - a.created_at)
    window.fetch = async (url, init = {}) => {
        const u = new URL(url, location.href)
        if (init.method === 'POST') {
            const said = JSON.parse(init.body)
            if (said.op === 'mark_read') { marks.push(said.moment_ids); for (const id of said.moment_ids) read.add(id) }
            return Response.json({ ok: true })
        }
        const who = u.searchParams.get('author_id'), before = u.searchParams.get('before'), limit = +u.searchParams.get('limit')
        const rows = all.filter((p) => !who || p.author_id === who), from = before ? rows.findIndex((p) => p.id === before) + 1 : 0
        const page = rows.slice(from, from + limit).map((p) => ({ ...p, unread: p.author_id !== 'owner' && !read.has(p.id) }))
        return Response.json({ ok: true, moments: page, cursor: from + limit < rows.length ? page.at(-1).id : null })
    }
    prefs.set('moments.looked', { known: [], until: now - 9999 })
    const app = { view: 'moments', identity: { id: 'x' }, ownerName: () => 'Me', identities: [] }
    const feed = mountMoments(app, $('#host'), { onUnread() {}, openDirect: (id) => direct.push(id) })
    await settle()
    check($$('.mom-post').length === 24 && $('.mom-more'), 'a page of everybody, and there is more')
    ${steps}
    $('#result').textContent = 'PASS'
} catch (err) { $('#result').textContent = 'FAIL: ' + err.message }
</script>`

test('the timeline of one author pages through that author alone, and is seen as soon as it is open', { skip }, async () => {
    assert.equal(await inChromium(fixture(`
        $('.mom-post [data-writer="ada"]').click()
        await settle()
        check($$('.mom-post').length === 24 && $$('.mom-post .mom-text').every((n) => +n.textContent.slice(5) % 2), 'a whole page of the author, not what is of them in the page of everybody')
        check(marks.flat().length === 24 && marks.flat().includes('p1'), 'all of it is marked as seen without scrolling: ' + marks.flat().length)
        $('.mom-more').click()
        await settle()
        check($$('.mom-post').length === 30 && !$('.mom-more'), 'with the last one there is nothing more to load')
        check(new Set(marks.flat()).size === 30, 'what was loaded later is seen too')
        check($('.mom-unread-strip [data-writer="bo"] i'), 'nobody else is marked')
    `)), 'PASS')
})

test('Escape leaves the timeline of one author, and then has nothing to do there', { skip }, async () => {
    assert.equal(await inChromium(fixture(`
        $('.mom-post [data-writer="bo"]').click()
        await settle()
        check($('[data-back]') && feed.escape(), 'Escape is for the timeline of one author')
        check(!$('[data-back]') && $$('.mom-post').length === 24 && !feed.escape(), 'everybody again')
    `)), 'PASS')
})

test('what is new closes by itself once one of it was gone to', { skip }, async () => {
    assert.equal(await inChromium(fixture(`
        $('[data-news]').click()
        check($$('.mom-news-list [data-goto]').length === 1, 'the list of what is new')
        $('[data-goto]').click()
        check(!$('.mom-news-list') && !$('[data-news]'), 'the list and its button are gone')
    `)), 'PASS')
})

test('the face of a partner has their timeline and the conversation, and that of the owner the timeline', { skip }, async () => {
    assert.equal(await inChromium(fixture(`
        const items = (node) => { node.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 90, clientY: 90 })); return $$('.menu button').map((b) => b.textContent.trim()) }
        check(items($('.mom-post > .mom-avatar[data-writer="owner"]')).join() === 'View timeline', 'the owner')
        check(items($('.mom-unread-strip button .mom-avatar')).join() === 'View timeline,Message', 'in the row on top')
        check(items($('.mom-post > .mom-avatar[data-writer="ada"]')).join() === 'View timeline,Message', 'at a post')
        $$('.menu button')[1].click()
        check(direct.join() === 'ada', 'the conversation with that partner')
    `)), 'PASS')
})

test('a long name leaves the time on its line', { skip }, async () => {
    assert.equal(await inChromium(fixture(`
        const head = $('.mom-post:has([data-writer="ada"]) header')
        check(head.getBoundingClientRect().height < 24, 'one line: ' + head.getBoundingClientRect().height)
        check(head.querySelector('span').getBoundingClientRect().right <= head.getBoundingClientRect().right + 1, 'the time is inside')
        check(head.querySelector('button').title.startsWith('Ada of'), 'the whole name is there to be read')
    `)), 'PASS')
})
