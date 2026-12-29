// Stop -> Stopping… -> idle in a real Chromium, in both themes, and what can be done without a model.
import assert from 'node:assert/strict'
import test from 'node:test'

import { inChromium, skip } from './chromium.mjs'

const fixture = `<!doctype html><html lang="zh-CN" data-theme="light"><meta charset="utf-8">
<link rel="stylesheet" href="/archive/archive.css">
<link rel="stylesheet" href="/tokens.css">
<link rel="stylesheet" href="/app.css">
<style>html,body,.app{height:100%;margin:0;}</style>
<div class="app" data-view="chat">
  <main class="pg-main">
    <header class="pg-bar">
      <div class="pg-crumb"><span class="title">Stop UX Test</span></div>
      <span class="state"></span>
      <span class="grow"></span>
    </header>
    <div class="pg-chatarea">
      <div class="pg-thread"><div class="pg-feed"></div></div>
      <div class="pg-composer-dock"></div>
    </div>
  </main>
  <div class="pg-layer"></div>
</div>
<output id="result">RUNNING</output>
<script type="module">
import * as composer from '/js/composer.js'
import * as onboarding from '/js/onboarding.js'
import * as chat from '/js/chat.js'
import { setLanguage } from '/js/i18n.js'
import { on, wireActions } from '/js/ui.js'

const $ = (s) => document.querySelector(s)
const check = (cond, msg) => { if (!cond) throw new Error(msg) }
const nextFrame = () => new Promise((r) => setTimeout(r, 25))
const visible = (el) => el?.checkVisibility({ visibilityProperty: true })

try {
    setLanguage('zh')
    $('.pg-composer-dock').innerHTML = composer.frameHtml()
        + '<div class="pg-status"><button type="button" class="pick where" hidden></button><button type="button" class="pick wt" hidden></button></div>'

    let isBusy = true
    const stopRequests = []
    let answer = { stopped: true }
    window.fetch = async (url, opts) => {
        const u = new URL(url, location.href)
        if (u.pathname === '/api/app/found') return Response.json({ needed: true })
        if (u.pathname === '/api/agent/stop' && opts && opts.method === 'POST') {
            stopRequests.push(JSON.parse(opts.body || '{}'))
            return Response.json(answer) // it is busy until what goes on has ended
        }
        return Response.json({})
    }

    const app = {
        view: 'chat',
        identity: { id: 'neon', name: 'Neon' },
        chat: 'c1',
        chats: [{ chat: 'c1', kind: 'branch', title: 'Stop UX Test', mode: 'full' }],
        life: { places: [], busy: ['c1'], stopping: [] },
        live: { c1: { job: 'j1', text: '', reasoning: '', since: Date.now() / 1000, step: { label: '运行 ssh slow_cmd' } } },
        stopping: {},
        records: { c1: [{ seq: 1, event: 'user', text: 'check remote', time: Date.now() / 1000 }] },
        approvals: [],
        values: { general: { thinking: 'collapsed' } },
        isDraft: () => false,
        row: () => app.chats[0],
        workspace: () => null,
        busy: () => isBusy,
        isStopping: (c = app.chat) => isBusy && (Boolean(app.stopping[c]) || (app.life.stopping || []).includes(c)),
        setStopping: (c, onVal) => { if (onVal) app.stopping[c] = true; else delete app.stopping[c] },
        kick: () => {},
        drawChat: () => {
            const s = $('.pg-bar .state')
            const stopping = app.isStopping(app.chat)
            s.className = 'state' + (stopping ? ' stopping' : isBusy ? ' busy' : '')
            s.textContent = stopping ? '● 正在停止…' : isBusy ? '● 运行中' : ''
            $('.pg-feed').innerHTML = chat.renderFeed(app.records.c1, {
                name: 'Neon', identity: 'neon', chat: 'c1', titles: {}, thinking: 'collapsed',
                busy: isBusy, stopping, live: isBusy ? app.live.c1 : null,
            }).join('')
            composer.draw(app)
        },
    }

    on('turn-stop', () => composer.stop(app))
    wireActions(document.body)

    await composer.loadSources()

    const verifyTheme = async (theme) => {
        document.documentElement.dataset.theme = theme
        isBusy = true
        app.stopping = {}
        app.life.stopping = []
        stopRequests.length = 0
        app.drawChat()
        await nextFrame()

        const btn = $('.pg-compose .stop')
        const stateEl = $('.pg-bar .state')
        check(btn && !btn.hidden, theme + ': stop button visible while busy')
        check(!btn.disabled && !btn.classList.contains('is-stopping'), theme + ': initial ready state')
        check(stateEl.textContent === '● 运行中', theme + ': header shows running')
        const readyRect = btn.getBoundingClientRect()
        check(readyRect.width >= 26 && readyRect.height >= 26, theme + ': stop button has tangible hitbox')

        // 1. Click Stop -> immediate is-stopping with spinner + header/feed Stopping… even after HTTP returns
        btn.click()
        await nextFrame()
        check(stopRequests.length === 1, theme + ': a click asks once to stop')
        check(btn.classList.contains('is-stopping') && btn.disabled, theme + ': stays in is-stopping after HTTP returns while busy')
        const spinEl = btn.querySelector('.spin')
        check(Boolean(spinEl), theme + ': renders centered spinner inside stop button')
        const bRect = btn.getBoundingClientRect(), sRect = spinEl.getBoundingClientRect()
        check(Math.abs((sRect.left + sRect.width / 2) - (bRect.left + bRect.width / 2)) <= 1.5, theme + ': spinner horizontally centered inside stop button')
        check(Math.abs((sRect.top + sRect.height / 2) - (bRect.top + bRect.height / 2)) <= 1.5, theme + ': spinner vertically centered inside stop button')
        check(stateEl.classList.contains('stopping') && stateEl.textContent === '● 正在停止…', theme + ': header switches to Stopping…')
        check($('.pg-feed').textContent.includes('正在停止…'), theme + ': live feed indicator switches to Stopping…')
        check($('.pg-feed').querySelectorAll('.spin').length === 1, theme + ': feed preserves single-spinner invariant')
        const stopBorder = getComputedStyle(btn).borderColor
        check(stopBorder && stopBorder !== 'rgba(0, 0, 0, 0)', theme + ': stopping button border visible in ' + theme)

        // 2. Stopping again while it stops asks nothing more
        await composer.stop(app)
        check(stopRequests.length === 1, theme + ': what is being stopped is not asked again')

        // 3. Nothing was there to stop: the button is ready again
        app.stopping = {}
        answer = { stopped: false }
        app.drawChat()
        btn.click()
        await nextFrame()
        check(stopRequests.length === 2 && !btn.disabled && !btn.classList.contains('is-stopping'), theme + ': ready again when nothing was stopped')
        answer = { stopped: true }

        // 4. Turn settles (busy=false) -> stop button hides and header clears
        isBusy = false
        app.setStopping('c1', false)
        app.drawChat()
        await nextFrame()
        check(btn.hidden === true, theme + ': stop button hides once idle')
        check(stateEl.textContent === '', theme + ': header clears once idle')

        // With no configured model, the first run and composer take turns offering setup.
        const pick = $('.pg-compose [data-act="model-pick"]')
        await onboarding.start(app)
        const later = $('[data-later]')
        check(visible(later) && !visible(pick), theme + ': only the first run prompts for a model')
        later.click()
        check(!visible(later) && visible(pick), theme + ': deferring setup restores the model picker')
        check($('.pg-compose .send').disabled, theme + ': Send remains disabled without a model')
    }

    await verifyTheme('light')
    await verifyTheme('dark')

    $('#result').textContent = 'PASS'
} catch (err) {
    $('#result').textContent = 'FAIL: ' + (err && err.stack ? err.stack : String(err))
}
</script>`

test('the stop button is hidden, ready or stopping', async () => {
    globalThis.location ??= { href: 'http://127.0.0.1/', search: '', pathname: '/' }
    globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} }
    const { stopButtonState } = await import('../packages/app/ui/static/js/composer.js')
    const app = (busy, stopping) => ({ chat: 'c1', busy: () => busy, isStopping: () => stopping })
    assert.deepEqual([stopButtonState(null), stopButtonState(app(false, false)), stopButtonState(app(false, true)), stopButtonState(app(true, false)), stopButtonState(app(true, true))],
        ['hidden', 'hidden', 'hidden', 'ready', 'stopping'])
})

test('real Chromium verifies Stop and model setup in light and dark themes', { skip }, async () => {
    assert.equal(await inChromium(fixture, { lang: 'zh-CN' }), 'PASS')
})
