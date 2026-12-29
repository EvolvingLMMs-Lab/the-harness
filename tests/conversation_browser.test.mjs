// A conversation beside the list it is chosen from, in a real Chromium, in both themes: what was said, what waits, what goes on, and where it branched.
import assert from 'node:assert/strict'
import test from 'node:test'

import { inChromium, skip } from './chromium.mjs'

const fixture = `<!doctype html><html lang="zh"><meta charset="utf-8">
<link rel="stylesheet" href="/archive/archive.css">
<link rel="stylesheet" href="/tokens.css">
<link rel="stylesheet" href="/app.css">
<style>html,body,.app{height:100%;margin:0;}</style>
<div class="app" data-view="chat"><div class="app-body"><div id="side" style="display:flex;height:100%"></div>
<main class="pg-main"><section class="pg-chatarea"><div class="pg-thread"><div class="pg-feed"></div></div></section></main></div><div class="pg-layer"></div></div>
<output id="result" hidden>RUNNING</output>
<script type="module">
import * as sidebar from '/js/sidebar.js'
import { renderFeed } from '/js/chat.js'
import { setLanguage } from '/js/i18n.js'
import { on, wireActions } from '/js/ui.js'
const $ = (selector) => document.querySelector(selector), box = (selector) => $(selector).getBoundingClientRect()
const check = (condition, message) => { if (!condition) throw new Error(message) }
const now = Date.now() / 1000
const said = (seq, event, text) => ({ seq, id: '/App/chat/you/' + seq, event, text, time: now - 100 + seq })
const records = {
    main: [said(1, 'user', '帮我看一下版本'), said(2, 'reply', '好，我先查现在装的是哪一版。'), said(3, 'user', 'a'.repeat(400))],
    'c-1': [said(1, 'user', '帮我看一下版本'), said(2, 'reply', '好，我先查现在装的是哪一版。'), said(4, 'user', '换一种说法')],
}
const app = {
    view: 'chat', section: null, chat: 'main', identity: { id: 'nova', name: 'Nova' }, life: { busy: ['main'] }, refreshList: async () => {},
    chats: [{ chat: 'main', kind: 'main', updated: now }, { chat: 'c-1', kind: 'branch', title: '一个名字很长很长很长很长很长很长很长很长很长很长的分支', updated: now, branched: { chat: 'main' } }],
    workspaces: [{ workspace: '/App/terminal/repo', title: 'repo', state: 'connected', running: 0, place: { folder: '/repo' } }],
}
function draw() {
    sidebar.draw(app)
    const main = app.chat === 'main'
    $('.pg-feed').innerHTML = renderFeed(records[app.chat], { name: 'Nova', identity: 'nova', chat: app.chat, own: true, busy: main, live: { since: now - 5, step: { label: '/App/terminal execute' } },
        waiting: main ? [{ id: 'w1', text: '查完顺便发我一眼', queued: now }] : [], state: main ? 'open' : 'paused', meta: main ? {} : { kind: 'branch', branched: { chat: 'main', seq: 2, after: 2 } } }).join('')
}
try {
    setLanguage('zh')
    $('#side').innerHTML = sidebar.frameHtml()
    sidebar.mount(app)
    sidebar.actions(app)
    on('chat-open', (node) => { app.chat = node.dataset.arg; draw() })
    wireActions(document.body)
    const asked = new URLSearchParams(location.search)
    for (const theme of asked.has('theme') ? [asked.get('theme')] : ['light', 'dark']) {
        document.documentElement.dataset.theme = theme
        app.chat = 'main'
        draw()
        const feed = $('.pg-feed'), rows = [...feed.children].map((row) => row.dataset.seq || (row.dataset.waiting ? 'waiting' : row.classList.contains('think') ? 'now' : 'other'))
        check(rows.join() === '1,2,3,waiting,now', theme + ': what waits comes after what was said, and what goes on after that: ' + rows)
        check(feed.scrollWidth <= feed.clientWidth, theme + ': a long word does not widen the conversation')
        const mine = box('[data-seq="1"] .me'), theirs = box('[data-seq="2"]')
        check(mine.left > theirs.left && mine.right <= feed.getBoundingClientRect().right, theme + ': what the person said is at the right')
        check($('[data-waiting]').textContent.includes('等待中') && !$('[data-waiting] button'), theme + ': what waits says so, with nothing to press')
        check($('.think .spin').getBoundingClientRect().width > 0, theme + ': what goes on has a spinner')
        check(getComputedStyle($('[data-seq="2"] .md')).color !== getComputedStyle(document.body).backgroundColor, theme + ': the text has the color of the page')
        const branch = box('.pg-row.branch'), side = box('.pg-side')
        check(branch.width > 0 && branch.right <= side.right, theme + ': the long name of a branch stays in the list')
        $('.pg-row.branch [data-act="chat-open"]').click()
        check($('.pg-row.branch [aria-current="page"]') && $('[data-seq="4"]'), theme + ': a click opens the branch')
        const order = [...feed.children].map((row) => row.dataset.seq || (row.classList.contains('branch-line') ? 'line' : 'card'))
        check(order.join() === '1,2,line,4,card', theme + ': the line is where the branch begins, and why nothing is taken comes last: ' + order)
    }
    if (asked.has('chat')) { app.chat = asked.get('chat'); draw() }
    $('#result').textContent = 'PASS'
} catch (error) { $('#result').textContent = 'FAIL: ' + error.stack }
</script>`

test('a conversation and its branch are shown whole and in order in both themes', { skip }, async () => {
    const shots = Object.fromEntries(['light', 'dark'].flatMap((theme) => ['main', 'c-1'].map((chat) => [`conversation-${chat}-${theme}`, `theme=${theme}&chat=${chat}`])))
    assert.equal(await inChromium(fixture, { lang: 'zh-CN', shots }), 'PASS')
})
