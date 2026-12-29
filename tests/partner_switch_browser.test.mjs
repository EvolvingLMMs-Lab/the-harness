// HARNESS_TEST_CHROME=/path/to/chrome node --test tests/partner_switch_browser.test.mjs
import assert from 'node:assert/strict'
import test from 'node:test'
import { inChromium, skip } from './chromium_page.mjs'
import { wholeApp } from './whole_app_page.mjs'

test('a list of the partners that was asked for before another one was chosen leaves the chosen one open', { skip }, async () => {
    assert.equal(await inChromium(wholeApp(`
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
    assert.equal(await inChromium(wholeApp(`
        host.current = 'mika'
        worn()
        await settle(500)
        check(host.lists === 2, 'the list is read again: ' + host.lists)
        isOpen('J', 'j', 'the list was read')
    `)), 'PASS')
})

test('when the open partner is no longer there, the conversation of another is opened', { skip }, async () => {
    assert.equal(await inChromium(wholeApp(`
        host.partners.shift()
        host.current = 'mika'
        worn()
        await settle(500)
        happened()
        await settle(1500)
        isOpen('Mika', 'mika', 'J is gone')
    `)), 'PASS')
})

test('the open list of partners stays open when what it shows changes, with the row that is about to be pressed where it is', { skip }, async () => {
    assert.equal(await inChromium(wholeApp(`
        $('.us-agent-picker').click()
        const row = $('[data-pick-id="mika"]'), search = $('.us-agent-search')
        check(search === document.activeElement, 'the search has the keyboard')
        row.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }))
        host.partners = [{ id: 'nova', name: 'Nova' }, { id: 'j', name: 'Jay' }, { id: 'mika', name: 'Mika the second' }]
        worn()
        await settle(500)
        check($('.us-agent-menu'), 'the list is open')
        check(row.isConnected, 'the row is the same')
        check(search === document.activeElement, 'the search still has the keyboard')
        check(row.innerText.includes('Mika the second'), 'the row says what is so now: ' + row.innerText)
        check(open().partner === 'Jay', 'the button too: ' + open().partner)
        check([...document.querySelectorAll('.us-agent-opt')].map((one) => one.dataset.pickId).join() === 'j,mika,nova', 'who came is last')
        row.click()
        await settle()
        check(!$('.us-agent-menu'), 'the list is closed')
        check(open().said.includes('hello from mika'), 'Mika is open')
    `)), 'PASS')
})
