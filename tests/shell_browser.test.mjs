// HARNESS_TEST_CHROME=/path/to/chrome node --test tests/shell_browser.test.mjs
// What the parts of the shell have in common: one Escape closes one layer, the keyboard goes back to where the layer was opened, and a row of a list
// has one menu, under the right button, the menu key and the keys that its items name.
import assert from 'node:assert/strict'
import test from 'node:test'
import { inChromium, skip } from './chromium_page.mjs'
import { wholeApp } from './whole_app_page.mjs'

const shell = (steps) => wholeApp(`
    const key = (key, more = {}) => (document.activeElement || document.body).dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...more }))
    const chord = (name, more = {}) => key(name, { ctrlKey: true, ...more })
    const shown = (selector) => { const one = $(selector); return !!one && one.getClientRects().length > 0 }
    const at = () => { const one = document.activeElement; return one.dataset.act || one.className || one.tagName }
    const right = (node) => node.dispatchEvent(new PointerEvent('contextmenu', { bubbles: true, cancelable: true, pointerType: 'mouse', clientX: 90, clientY: 90 }))
    const labels = () => [...document.querySelectorAll('.menu .mi b')].map((one) => one.textContent).join()
    ${steps}`)

test('one Escape closes one layer, and the keyboard is back where the layer was opened', { skip }, async () => {
    assert.equal(await inChromium(shell(`
        for (const [button, layer] of [['.pg-bar .overview-toggle', '.pg-panel'], ['.pg-bar .term-toggle', '.pg-term-drawer']]) {
            $(button).focus(); $(button).click()
            await settle()
            check(shown(layer), layer + ' is open')
            check(layer !== '.pg-panel' || at() === 'tools-close', 'the keyboard is in the panel: ' + at())
            if (layer === '.pg-panel') { happened(); await settle(600); check(at() === 'tools-close', 'and stays there: ' + at()) }
            $(button).click()
            await settle()
            check(!shown(layer) && document.activeElement === $(button), layer + ' is closed: ' + at())
        }
        const more = $('.rail-more')
        more.focus(); more.click()
        await settle()
        ;[...document.querySelectorAll('.menu .mi')].find((one) => one.innerText.startsWith('Settings')).click()
        await settle(500)
        check(shown('.pg-settings'), 'the settings are open')
        $('.pg-settings button').focus()
        chord('/')
        await settle()
        check($('.dlg.shortcuts'), 'the shortcuts are over the settings')
        key('Escape')
        await settle()
        check(!$('.dlg.shortcuts') && shown('.pg-settings'), 'only the shortcuts are closed')
        key('Escape')
        await settle()
        check(!shown('.pg-settings'), 'then the settings')
        check(document.activeElement === more, 'back at the button: ' + at())
    `)), 'PASS')
})

test('the shortcuts close under the key that opens them', { skip }, async () => {
    assert.equal(await inChromium(shell(`
        chord('/')
        await settle()
        check($('.dlg.shortcuts'), 'open')
        chord('/')
        await settle()
        check(!$('.dlg.shortcuts'), 'closed')
    `)), 'PASS')
})

test('a row has one menu, under the right button and the menu key, and its keys work without it', { skip }, async () => {
    assert.equal(await inChromium(shell(`
        right($('.pg-row[data-chat="main"]'))
        await settle()
        check(labels() === 'Message,Open in workspace,View profile,Rename', 'the row of the conversation: ' + labels())
        key('Escape')
        check(!$('.menu'), 'closed')
        $('.us-agent-picker').focus(); $('.us-agent-picker').click()
        const mika = $('[data-pick-id="mika"]')
        right(mika)
        await settle()
        check(labels() === 'Message,Open in workspace,View profile,Rename', 'a partner: ' + labels())
        key('Escape')
        await settle()
        check(!$('.menu') && $('.us-agent-menu'), 'the list is still open')
        mika.focus()
        key('F2')
        await settle()
        check($('.dlg input')?.value === 'Mika', 'F2 asks for the name: ' + $('.dlg')?.innerText)
        key('Escape')
        await settle()
        check(!$('.dlg') , 'and does nothing more')
        $('.rail-me').focus()
        $('.rail-me').dispatchEvent(new PointerEvent('contextmenu', { bubbles: true, cancelable: true, pointerType: '' }))
        await settle()
        check(labels() === 'Online,Focus,Away,Change name', 'the owner: ' + labels())
    `)), 'PASS')
})

test('what the person is called is the same word everywhere, and can be changed', { skip }, async () => {
    assert.equal(await inChromium(shell(`
        const said = []
        answers['/api/agent/owner'] = (q, given) => { if (given) said.push(given.name); return { name: said.at(-1) || '' } }
        check($('.rail-me-av').textContent === 'M', 'nobody said: ' + $('.rail-me-av').textContent)
        $('.rail-me').focus()
        key('F2')
        await settle()
        $('.dlg input').value = 'Lin'
        $('.dlg .btn:not(.quiet)').click()
        await settle()
        check(said.join() === 'Lin' && $('.rail-me-av').textContent === 'L', 'changed: ' + said + ' ' + $('.rail-me-av').textContent)
    `)), 'PASS')
})

test('checking for an update says in its place what it is at', { skip }, async () => {
    assert.equal(await inChromium(shell(`
        let go
        const answer = { mode: 'manual', shell: { phase: 'latest', version: '1.2.3' } }
        answers['/api/app/update'] = async (q, given) => { if (given) await new Promise((resolve) => { go = resolve }); return answer }
        $('.rail-more').click()
        const item = () => [...document.querySelectorAll('.menu .mi')].at(-1)
        check(item().innerText.startsWith('Check for updates'), 'it can be asked for: ' + item().innerText)
        item().click()
        await settle()
        check(item()?.disabled && item().innerText.includes('Checking'), 'it checks: ' + item()?.innerText)
        go()
        await settle()
        check(item().innerText.includes('Up to date'), 'it is known: ' + item().innerText)
        answer.shell = { phase: 'error', error: 'no net' }
        item().click()
        await settle()
        go()
        await settle()
        check(item().innerText.includes('Could not check') && item().innerText.includes('Try again'), 'it failed: ' + item().innerText)
    `)), 'PASS')
})

test('the global search finds the pages, common commands and partners by name, and shows a message without its Markdown', { skip }, async () => {
    assert.equal(await inChromium(shell(`
        answers['/api/agent/find'] = () => ({ chats: [], events: [], messages: [{ identity: 'mika', chat: 'main', title: 'Main conversation', seq: 1, time: 1, mine: false, text: '**bold** and [a link](https://a.b)' }] })
        chord('k')
        await settle()
        const field = $('.pal input'), found = async (words, wait = 0) => {
            field.value = words
            field.dispatchEvent(new Event('input'))
            await settle(wait)
            return [...document.querySelectorAll('.po')].map((one) => one.querySelector('.pt').textContent + '|' + one.querySelector('.pg').textContent)
        }
        for (const title of ['Messages', 'Workspace', 'Calendar', 'Customize', 'Moments', 'New agent', 'Open folder…', 'Check for updates']) check((await found(title))[0].startsWith(title + '|'), title + ': ' + (await found(title))[0])
        check((await found('toggle theme')).length >= 3, 'the theme: ' + await found('toggle theme'))
        check((await found('mika')).includes('Mika|Agent'), 'a partner: ' + await found('mika'))
        check((await found('bold', 400)).some((one) => one.startsWith('bold and a link|Mika · ')), 'a message: ' + await found('bold', 400))
    `)), 'PASS')
})

test('a branch from the last message begins with nothing written', { skip }, async () => {
    assert.equal(await inChromium(shell(`
        const records = [{ seq: 1, id: '/m/1', event: 'reply', time: 1, text: 'hello' }, { seq: 2, id: '/m/2', event: 'user', from_owner: true, time: 2, text: 'my own words' }]
        answers['/api/agent/chat'] = (q) => ({ chat: q.get('chat'), meta: {}, records: q.get('chat') === 'main' ? records : records.slice(0, 1), has_more: false, oldest_seq: 1, busy: false, stopping: false, state: 'running', problem: null, live: null, waiting: [] })
        await choose('mika')
        const field = $('.pg-compose textarea')
        check($('.pg-feed').innerText.includes('my own words'), 'it is said: ' + $('.pg-feed').innerText)
        field.focus()
        field.value = '/branch'
        field.dispatchEvent(new Event('input', { bubbles: true }))
        await settle()
        key('Enter')
        await settle(500)
        check(field.value === '', 'nothing is written: ' + field.value)
        check($('.pg-feed').innerText.includes('hello') && !$('.pg-feed').innerText.includes('my own words'), 'a branch from the answer is open: ' + $('.pg-feed').innerText)
    `)), 'PASS')
})

test('what is to stop is what went on when it was asked: what begins after that goes on, and can be stopped', { skip }, async () => {
    assert.equal(await inChromium(shell(`
        const now = { busy: true, stopping: false }, asked = []
        let answer
        answers['/api/agent/life'] = () => ({ busy: now.busy ? ['main'] : [], stopping: now.stopping ? ['main'] : [] })
        answers['/api/agent/chat'] = () => ({ chat: 'main', meta: {}, records: [], has_more: false, state: 'running', problem: null, live: null, waiting: [], ...now })
        answers['/api/agent/stop'] = (q, said) => { asked.push(said.chat); return new Promise((resolve) => { answer = resolve }) }
        await choose('mika')
        const button = $('.pg-compose .stop'), stops = () => button.classList.contains('is-stopping')
        check(shown('.pg-compose .stop') && !stops(), 'it goes on')
        button.click(); button.click()
        await settle()
        check(stops() && asked.length === 1, 'asked once: ' + asked.length)
        now.stopping = true
        answer({ chat: 'main', stopped: true, stopping: true })
        await settle(400)
        check(stops(), 'it is to stop')
        now.stopping = false // that is over, and a new message led to another
        happened()
        await settle(600)
        check(shown('.pg-compose .stop') && !stops(), 'the other goes on')
        button.click()
        await settle()
        check(stops() && asked.length === 2, 'and is asked to stop: ' + asked.length)
        now.busy = false
        answer({ chat: 'main', stopped: false, stopping: false })
        await settle(600)
        check(!shown('.pg-compose .stop'), 'nothing goes on')
    `)), 'PASS')
})

test('an answer to a stop that comes late says nothing of what goes on by then, and one that fails can be asked again', { skip }, async () => {
    assert.equal(await inChromium(shell(`
        const now = { busy: true, stopping: false }, asked = []
        let answer
        answers['/api/agent/life'] = () => ({ busy: now.busy ? ['main'] : [], stopping: now.stopping ? ['main'] : [] })
        answers['/api/agent/chat'] = () => ({ chat: 'main', meta: {}, records: [], has_more: false, state: 'running', problem: null, live: null, waiting: [], ...now })
        answers['/api/agent/stop'] = (q, said) => { asked.push(said.chat); return new Promise((resolve, reject) => { answer = resolve; answer.fails = reject }) }
        await choose('mika')
        const button = $('.pg-compose .stop'), stops = () => button.classList.contains('is-stopping')
        button.click()
        check(stops(), 'it says so at once')
        now.stopping = true
        await settle(600)
        check(stops(), 'it is to stop')
        now.stopping = false // that is over, and a new message led to another, before the answer
        await settle(600)
        check(shown('.pg-compose .stop') && !stops(), 'the other goes on')
        const seen = []
        new MutationObserver(() => seen.push(stops())).observe(button, { attributes: true })
        answer({ chat: 'main', stopped: true, stopping: true })
        await settle(600)
        check(!stops() && !seen.includes(true), 'and still does: ' + seen)
        button.click()
        check(stops() && asked.length === 2, 'and is asked to stop: ' + asked.length)
        answer.fails(new Error('gone'))
        await settle(600)
        check(shown('.pg-compose .stop') && !stops(), 'it goes on, as that failed')
        button.click()
        check(stops() && asked.length === 3, 'and is asked again: ' + asked.length)
    `)), 'PASS')
})

test('a read that comes after the stream said more does not bring back what went on before', { skip }, async () => {
    assert.equal(await inChromium(shell(`
        const state = (busy, stopping) => ({ chat: 'main', meta: {}, records: [], has_more: false, state: 'running', problem: null, live: null, waiting: [], busy, stopping })
        const streams = []
        window.EventSource = class {
            static CLOSED = 2
            readyState = 1
            constructor() { streams.push(this) }
            addEventListener(name, told) { this.tell = (what) => told({ data: JSON.stringify(what) }) }
            close() {}
        }
        answers['/api/agent/life'] = () => ({ busy: ['main'], stopping: [] })
        answers['/api/agent/chat'] = () => state(true, false)
        answers['/api/agent/stop'] = () => ({ chat: 'main', stopped: true, stopping: true })
        await choose('mika')
        const button = $('.pg-compose .stop'), say = (...how) => streams.at(-1).tell(state(...how))
        say(true, false)
        await settle()
        let read
        answers['/api/agent/chat'] = () => new Promise((resolve) => { read = resolve })
        button.click()
        await settle()
        check(read, 'it is read again after the answer')
        say(true, true)
        say(false, false)
        await settle()
        check(!shown('.pg-compose .stop'), 'it is over')
        read(state(true, true))
        await settle()
        check(!shown('.pg-compose .stop'), 'and stays so')
    `)), 'PASS')
})

test('the row of a workspace has the same menu under its button as under the right button', { skip }, async () => {
    assert.equal(await inChromium(shell(`
        answers['/api/agent/workspaces'] = () => ({ workspaces: [{ workspace: '/App/terminal/site', title: 'site', state: 'connected', place: { folder: 'C:/work/site' } }] })
        await choose('mika')
        const row = $('.pg-ws')
        check(row, 'the workspace is listed')
        row.querySelector('[data-act="workspace-menu"]').click()
        await settle()
        const under = labels()
        check(under.startsWith('Copy path'), 'under the button: ' + under)
        key('Escape')
        await settle()
        right(row)
        await settle()
        check(labels() === under, 'under the right button: ' + labels())
    `)), 'PASS')
})

test('the global search begins with the pages of the rail, in its order and with its icons', { skip }, async () => {
    assert.equal(await inChromium(shell(`
        chord('k')
        await settle()
        const drawn = (one, name) => [one.querySelector(name).textContent, one.querySelector('svg').innerHTML].join()
        const rail = [...document.querySelectorAll('[data-rail-page]')].map((one) => drawn(one, '.rail-label'))
        const found = [...document.querySelectorAll('.pal-list .po')].slice(0, 5).map((one) => drawn(one, '.pt'))
        check(rail.length === 5 && found.join('|') === rail.join('|'), found.join('|'))
        check([...document.querySelectorAll('.pal-list .po .pt')].filter((one) => one.textContent === 'Calendar').length === 1, 'each once')
    `)), 'PASS')
})

test('a notice that stays covers nothing: every page is that much lower, and a conversation at its end stays at its end', { skip }, async () => {
    assert.equal(await inChromium(shell(`
        const { toast } = await import('/js/ui.js')
        const records = Array.from({ length: 40 }, (_, n) => ({ seq: n + 1, event: 'reply', time: n + 1, text: 'hello, line ' + (n + 1) }))
        answers['/api/agent/chat'] = () => ({ chat: 'main', meta: {}, records, has_more: false })
        await choose('mika')
        await settle(500)
        const feed = $('.pg-feed'), left = () => Math.round(feed.scrollHeight - feed.scrollTop - feed.clientHeight), bottom = (selector) => $(selector).getBoundingClientRect().bottom
        feed.scrollTop = feed.scrollHeight
        await settle()
        check(feed.scrollHeight > feed.clientHeight && left() <= 1, 'the conversation is at its end: ' + left())
        const before = feed.clientHeight
        const notice = toast('Something to decide', { persistent: true, action: { label: 'Do it', run() {} }, secondaryAction: { label: 'Dismiss' } })
        await settle()
        notice.element.style.animation = 'none' // no frame is drawn here, so its entrance does not end
        const own = notice.element.getBoundingClientRect(), top = own.top
        check(own.height > 0 && own.bottom <= innerHeight, 'it is seen: ' + JSON.stringify(own) + ' ' + innerHeight)
        for (const part of ['.pg-feed', '.pg-composer-dock', '.pg-side']) check(bottom(part) <= top, part + ' ends above it: ' + bottom(part) + ' ' + top)
        check(feed.clientHeight < before && left() <= 1, 'the end is still in view: ' + left())
        const last = [...feed.querySelectorAll('[data-seq]')].at(-1).getBoundingClientRect()
        check(last.bottom <= top && last.bottom <= $('.pg-composer-dock').getBoundingClientRect().top, 'and so is the last reply')
        feed.scrollTop = 100
        await settle()
        for (const [page, selector] of [['calendar', '.pc'], ['commons', '.pg-commons']]) {
            if (!$('[data-rail-page="' + page + '"]')) continue
            $('[data-rail-page="' + page + '"]').click()
            await settle(400)
            check(shown(selector) && bottom(selector) <= top, page + ' ends above it')
        }
        $('[data-rail-page="work"]').click()
        await settle(300)
        toast('Saved')
        check(!$('.toasts').contains(notice.element) && $('.toasts .toast').innerText === 'Saved', 'what goes by itself is over the page')
        const place = feed.scrollTop
        notice.element.querySelector('.ta-sec').click()
        await settle()
        check(!shown('.notices') && feed.clientHeight === before, 'nothing is left of it')
        check(feed.scrollTop === place && left() > 100, 'one who reads further up stays there: ' + feed.scrollTop)
    `)), 'PASS')
})
