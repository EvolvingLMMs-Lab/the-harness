// HARNESS_TEST_CHROME=/path/to/chrome node --test tests/subwindow_browser.test.mjs
// End-to-end real Chromium verification of nested sub-windows in sidebar, inline child_chat cards,
// parent breadcrumb navigation, and delegated prompt styling across light and dark themes.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { readFile, mkdtemp, rm } from 'node:fs/promises'
import { createServer } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'

const chrome = process.env.HARNESS_TEST_CHROME
const chromeFlags = process.env.HARNESS_TEST_CHROME_OUTER_SANDBOX === '1' ? ['--no-sandbox', '--disable-breakpad'] : []
const screenshotDir = process.env.HARNESS_SCREENSHOT_DIR || ''
const staticRoot = new URL('../packages/app/ui/static/', import.meta.url)

function buildFixture({ initialTheme = 'light', initialChat = 'c-parent', staticPreview = false } = {}) {
    return `<!doctype html><html lang="zh-CN" data-theme="${initialTheme}"><meta charset="utf-8">
<link rel="stylesheet" href="/archive/archive.css">
<link rel="stylesheet" href="/tokens.css">
<link rel="stylesheet" href="/app.css">
<style>html,body,.app{height:100%;margin:0;}</style>
<div class="app" data-view="chat">
  <div class="app-body">
    <div id="side-host" style="display:flex;height:100%;"></div>
    <main class="pg-main">
      <div class="pg-stage">
        <header class="pg-bar">
          <div class="pg-crumb">
            <span class="crumb-proj" hidden></span>
            <span class="crumb-sep" hidden>/</span>
            <button type="button" class="crumb-parent" data-act="chat-open" hidden></button>
            <span class="crumb-psep" hidden>/</span>
            <h1 class="title"></h1>
          </div>
          <span class="state"></span>
          <span class="grow"></span>
        </header>
        <div class="pg-canvas">
          <div class="pg-center">
            <section class="pg-chatarea">
              <div class="pg-thread"><div class="pg-feed"></div></div>
            </section>
          </div>
        </div>
      </div>
    </main>
  </div>
</div>
<output id="result" style="position:fixed;bottom:0;right:0;opacity:0;pointer-events:none;">RUNNING</output>
<script type="module">
import * as sidebar from '/js/sidebar.js'
import * as chat from '/js/chat.js'
import { setLanguage } from '/js/i18n.js'
import { on, wireActions } from '/js/ui.js'

const $ = (s) => document.querySelector(s)
const check = (cond, msg) => { if (!cond) throw new Error(msg) }
const nextFrame = () => new Promise((r) => setTimeout(r, 25))

try {
    setLanguage('zh')
    $('#side-host').innerHTML = sidebar.frameHtml()
    const now = Date.now() / 1000
    const chats = [
        { chat: 'main', kind: 'main', title: '主对话', updated: now - 300, children_count: 7 },
        { chat: 'c-main-sub', kind: 'new', title: 'Round 4: Context-overflow breaker', parent_chat: 'main', created_by: 'agent', updated: now - 30, unread: 1, preview: '已整理 3 项升级建议' },
        { chat: 'c-main-sub-2', kind: 'new', title: 'Round 3: Replay truthfulness', parent_chat: 'main', created_by: 'agent', updated: now - 60, preview: '回放契约核验' },
        { chat: 'c-main-sub-3', kind: 'new', title: 'Round 2: BT dry-run preview', parent_chat: 'main', created_by: 'agent', updated: now - 90, preview: '行为树预演' },
        { chat: 'c-main-sub-4', kind: 'new', title: 'Fix skill crystallization loader', parent_chat: 'main', created_by: 'agent', updated: now - 120, preview: '加载器守卫' },
        { chat: 'c-main-sub-5', kind: 'new', title: '热修：Windows getuid 崩溃', parent_chat: 'main', created_by: 'agent', updated: now - 150, preview: 'Windows 隔离修复' },
        { chat: 'c-main-sub-6', kind: 'new', title: '收尾：linked worktree 空间归属', parent_chat: 'main', created_by: 'agent', updated: now - 180, preview: 'Worktree 归属' },
        { chat: 'c-main-sub-7', kind: 'new', title: 'Phase 1-2：能力 SSOT 演进', parent_chat: 'main', created_by: 'agent', updated: now - 210, preview: '能力 SSOT' },
        { chat: 'c-parent', kind: 'new', title: '实现自主开窗与子窗口', place: 'p-harness', updated: now - 10, children_count: 2 },
        { chat: 'c-sub-1', kind: 'new', title: '后端 Scope 与 L4 护栏', parent_chat: 'c-parent', place: 'p-harness', created_by: 'agent', isolation: 'worktree', branch: 'harness/sub-scope', updated: now - 5, busy: false, preview: '全部 8 项契约测试通过' },
        { chat: 'c-sub-2', kind: 'new', title: '桌面端侧边栏嵌套验证', parent_chat: 'c-parent', place: 'p-harness', created_by: 'agent', isolation: 'worktree', branch: 'harness/sub-ui', updated: now - 2, busy: true, preview: '正在运行 Chromium 双主题测试' },
        { chat: 'c-new-win', kind: 'new', title: '排查 Windows 路径规范', place: 'p-harness', created_by: 'agent', isolation: 'worktree', branch: 'harness/win-path', updated: now - 60, preview: '独立新窗口' },
    ]
    const recordsByChat = {
        'c-parent': [
            { seq: 1, event: 'user', text: '把后端 L4 护栏和桌面端嵌套 UI 并行拆两个子窗口推进，各自走隔离 worktree。', from_owner: true, time: now - 90 },
            { seq: 2, event: 'child_chat', state: 'opened', child: 'c-sub-1', title: '后端 Scope 与 L4 护栏', relation: 'sub', isolation: 'worktree', branch: 'harness/sub-scope', prompt: '实现 parent_chat 递归 Scope 与 L4 深度/并发护栏' },
            { seq: 3, event: 'child_chat', state: 'done', child: 'c-sub-1', title: '后端 Scope 与 L4 护栏', relation: 'sub', isolation: 'worktree', branch: 'harness/sub-scope', summary: '已完成递归 Scope、fork 上下文与 L4 护栏，8 项单测全部通过。' },
            { seq: 4, event: 'child_chat', state: 'opened', child: 'c-sub-2', title: '桌面端侧边栏嵌套验证', relation: 'sub', isolation: 'worktree', branch: 'harness/sub-ui', prompt: '验证侧边栏缩进、内联卡片跳转与明暗双主题对比度' },
            { seq: 5, event: 'reply', text: '已开启两个隔离 Worktree 子窗口并行推进：后端护栏已完成，桌面端 UI 正在运行验证，你可以随时点击上方卡片或左侧子窗口进入查看或插话。', time: now - 10 },
        ],
        'c-sub-1': [
            { seq: 1, event: 'user', text: '实现 parent_chat 递归 Scope 与 L4 深度/并发护栏，并补齐单测。', from_owner: false, delegated: true, sender: 'Neon', time: now - 80 },
            { seq: 2, event: 'reply', text: '已完成递归 Scope、fork 摘要初始化和 L4 深度/模式/并发护栏，全部 8 项契约测试通过。', time: now - 20 },
        ],
    }

    const app = {
        view: 'chat',
        section: null,
        chat: ${JSON.stringify(initialChat)},
        identity: { id: 'neon', name: 'Neon', avatar_preset: 'mint' },
        chats,
        approvals: [],
        life: {
            places: [{ id: 'p-harness', kind: 'folder', title: 'harness-policy', folder: 'C:/repo/harness-policy', git: true }],
            busy: ['c-sub-2'],
        },
        live: {},
        records: recordsByChat,
        refreshList: async () => {},
        openChat: async (cid) => {
            app.chat = cid
            renderAll()
        },
        showSide: () => {},
    }

    function renderBar() {
        const c = app.chats.find((x) => x.chat === app.chat) || app.chats[0]
        const proj = c.place ? 'harness-policy' : ''
        const parentRow = c.parent_chat ? app.chats.find((x) => x.chat === c.parent_chat) : null
        $('.crumb-proj').textContent = proj
        $('.crumb-proj').hidden = !proj
        $('.crumb-sep').hidden = !proj
        $('.crumb-parent').textContent = parentRow ? sidebar.title(parentRow) : ''
        $('.crumb-parent').dataset.arg = parentRow ? parentRow.chat : ''
        $('.crumb-parent').hidden = !parentRow
        $('.crumb-psep').hidden = !parentRow
        $('.pg-bar .title').textContent = sidebar.title(c)
    }

    function renderAll() {
        sidebar.draw(app)
        renderBar()
        const c = app.chats.find((x) => x.chat === app.chat) || app.chats[0]
        const recs = app.records[app.chat] || []
        $('.pg-feed').innerHTML = chat.renderFeed(recs, {
            name: 'Neon',
            identity: 'neon',
            chat: app.chat,
            chats: app.chats,
            isSubChat: Boolean(c && c.parent_chat),
            titles: {},
            thinking: 'collapsed',
            busy: Boolean(c && c.busy),
        }).join('')
    }

    sidebar.mount(app)
    sidebar.actions(app)
    on('chat-open', (n) => app.openChat(n.dataset.arg))
    wireActions(document.body)

    const verifyTheme = async (theme) => {
        document.documentElement.dataset.theme = theme
        app.chat = 'c-parent'
        renderAll()
        await nextFrame()

        // 1. Sidebar nests sub-windows under both main and project parent chat with left guide line
        const mainSubs = document.querySelector('.pg-sublist[data-parent="main"]')
        check(Boolean(mainSubs && mainSubs.querySelector('[data-chat="c-main-sub"]')), theme + ': main sub-window nested under main')
        check(mainSubs.querySelectorAll('.pg-row.is-sub').length === 5, theme + ': main sublist previews 5 of 7 sub-windows by default')
        const mainMoreBtn = mainSubs.querySelector('.pg-sub-more[data-act="group-more"][data-group="sub"][data-arg="main"]')
        check(Boolean(mainMoreBtn && mainMoreBtn.textContent.includes('展开显示')), theme + ': main sublist renders Show more button matching projects')
        mainMoreBtn.click()
        await nextFrame()
        const expandedMainSubs = document.querySelector('.pg-sublist[data-parent="main"]')
        check(expandedMainSubs.querySelectorAll('.pg-row.is-sub').length === 7, theme + ': clicking Show more reveals all 7 main sub-windows')
        const mainLessBtn = expandedMainSubs.querySelector('.pg-sub-more[data-act="group-more"][data-group="sub"][data-arg="main"]')
        check(Boolean(mainLessBtn && mainLessBtn.textContent.includes('收起显示')), theme + ': expanded main sublist renders Show less button')
        mainLessBtn.click()
        await nextFrame()
        check(document.querySelector('.pg-sublist[data-parent="main"]').querySelectorAll('.pg-row.is-sub').length === 5, theme + ': clicking Show less collapses main sublist back to 5')

        const parentSubs = document.querySelector('.pg-sublist[data-parent="c-parent"]')
        check(Boolean(parentSubs && parentSubs.querySelectorAll('.pg-row.is-sub').length === 2), theme + ': 2 sub-windows nested under c-parent')
        const parentRow = document.querySelector('.pg-row[data-chat="c-parent"]')
        const parentRowRect = parentRow.querySelector('.pg-chat').getBoundingClientRect()
        const subRowRect = parentSubs.querySelector('.pg-row[data-chat="c-sub-1"] .pg-chat').getBoundingClientRect()
        check(subRowRect.left > parentRowRect.left, theme + ': sub-window visually indented right of parent')
        const borderLeft = getComputedStyle(parentSubs).borderLeftWidth
        check(parseFloat(borderLeft) >= 1, theme + ': nested sublist renders visible left guide line')

        // 1b. Non-main parent .sub-tog stays clickable and never overlaps .more; collapsing works even with busy or active child
        const parentTog = parentRow.querySelector('.sub-tog')
        const parentMore = parentRow.querySelector('.more')
        const togRect = parentTog.getBoundingClientRect()
        const moreRect = parentMore.getBoundingClientRect()
        check(togRect.width > 0 && togRect.height > 0 && getComputedStyle(parentTog).pointerEvents !== 'none', theme + ': non-main .sub-tog is visible and clickable')
        check(moreRect.right <= togRect.left + 1, theme + ': .more sits cleanly left of .sub-tog without overlap')
        parentTog.click()
        await nextFrame()
        check(!document.querySelector('.pg-sublist[data-parent="c-parent"]'), theme + ': clicking .sub-tog collapses c-parent even while c-sub-2 is busy')
        const closedTog = document.querySelector('.pg-row[data-chat="c-parent"] .sub-tog')
        check(closedTog.getAttribute('aria-expanded') === 'false' && closedTog.classList.contains('has-busy'), theme + ': collapsed .sub-tog reflects aria-expanded=false and busy cue')
        closedTog.click()
        await nextFrame()
        check(Boolean(document.querySelector('.pg-sublist[data-parent="c-parent"]')), theme + ': clicking .sub-tog again re-expands c-parent')

        // 2. Parent feed renders clickable child_chat cards with live running spinner on c-sub-2 and done summary on c-sub-1
        const card1 = document.querySelector('.child-card[data-child-chat="c-sub-1"]')
        const card2 = document.querySelector('.child-card[data-child-chat="c-sub-2"]')
        check(Boolean(card1 && card1.classList.contains('is-done')), theme + ': completed sub-window card shows done state')
        check(Boolean(card2 && card2.classList.contains('is-running') && card2.querySelector('.spin')), theme + ': running sub-window card reflects live busy spinner')
        check(card1.getBoundingClientRect().height >= 40, theme + ': child card has visible layout height')

        // 3. Clicking child_chat card opens the sub-window, reveals clickable parent breadcrumb, and styles delegated prompt
        card1.click()
        await nextFrame()
        check(app.chat === 'c-sub-1', theme + ': clicking child card opens sub-window')
        // Collapsing c-parent MUST still work even while its child c-sub-1 is currently open
        document.querySelector('.pg-row[data-chat="c-parent"] .sub-tog').click()
        await nextFrame()
        check(!document.querySelector('.pg-sublist[data-parent="c-parent"]'), theme + ': clicking .sub-tog collapses c-parent even when its child is active')
        document.querySelector('.pg-row[data-chat="c-parent"] .sub-tog').click()
        await nextFrame()
        check(Boolean(document.querySelector('.pg-sublist[data-parent="c-parent"]')), theme + ': re-expanding c-parent restores active child row')
        const crumb = $('.crumb-parent')
        check(!crumb.hidden && crumb.textContent.includes('实现自主开窗与子窗口'), theme + ': top bar displays clickable parent breadcrumb')
        const delegatedBubble = $('.pe.say.me.delegated')
        check(Boolean(delegatedBubble), theme + ': delegated prompt styled distinctly from owner message')
        check(!document.querySelector('[data-act="msg-fork"]'), theme + ': nested sub-window hides fork button (max_depth=1)')

        // 4. Clicking parent breadcrumb jumps cleanly back to parent chat
        crumb.click()
        await nextFrame()
        check(app.chat === 'c-parent', theme + ': clicking parent breadcrumb returns to parent chat')
        check($('.crumb-parent').hidden, theme + ': parent breadcrumb hides on top-level chat')
    }

    if (${staticPreview ? 'true' : 'false'}) {
        renderAll()
        await nextFrame()
    } else {
        await verifyTheme('light')
        await verifyTheme('dark')
    }
    $('#result').textContent = 'PASS'
} catch (err) {
    $('#result').textContent = 'FAIL: ' + (err && err.stack ? err.stack : String(err))
}
</script>`
}

const mime = (p) => (p.endsWith('.js') ? 'text/javascript; charset=utf-8'
    : p.endsWith('.css') ? 'text/css; charset=utf-8'
        : p.endsWith('.svg') ? 'image/svg+xml'
            : p.endsWith('.ttf') ? 'font/ttf'
                : 'application/octet-stream')

function runChrome(args) {
    return new Promise((resolve, reject) => {
        const child = spawn(chrome, args, { stdio: ['ignore', 'pipe', 'pipe'] })
        let out = '', err = ''
        child.stdout.on('data', (c) => { out += c })
        child.stderr.on('data', (c) => { err += c })
        child.on('error', reject)
        child.on('close', (code) => resolve({ code, out, err }))
    })
}

test('real Chromium verifies nested sub-windows, child_chat cards, and parent breadcrumb in light and dark themes', { skip: !chrome }, async () => {
    const server = createServer(async (req, res) => {
        const url = new URL(req.url || '/', 'http://127.0.0.1')
        if (url.pathname === '/fixture.html') {
            const theme = url.searchParams.get('theme') || 'light'
            const chatId = url.searchParams.get('chat') || 'c-parent'
            const preview = url.searchParams.get('preview') === '1'
            res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' })
            res.end(buildFixture({ initialTheme: theme, initialChat: chatId, staticPreview: preview }))
            return
        }
        try {
            const rel = url.pathname.replace(/^\/+/, '')
            const data = await readFile(new URL(rel, staticRoot))
            res.writeHead(200, { 'Content-Type': mime(rel) })
            res.end(data)
        } catch {
            res.writeHead(404)
            res.end('not found')
        }
    })
    await new Promise((r) => server.listen(0, '127.0.0.1', r))
    const { port } = server.address()
    const profile = await mkdtemp(join(tmpdir(), 'harness-subwin-chrome-'))
    try {
        const res = await runChrome([
            '--headless=new', '--disable-gpu', '--no-first-run', '--disable-extensions',
            `--user-data-dir=${profile}`,
            '--window-size=1280,800',
            '--virtual-time-budget=6000',
            '--dump-dom',
            ...chromeFlags,
            `http://127.0.0.1:${port}/fixture.html`,
        ])
        assert.equal(res.code, 0, `chrome exited ${res.code}: ${res.err}`)
        const m = res.out.match(/<output id="result"[^>]*>([\s\S]*?)<\/output>/)
        assert.ok(m, `missing #result in DOM output: ${res.out.slice(0, 600)}`)
        assert.equal(m[1].trim(), 'PASS', m[1])

        if (screenshotDir) {
            for (const [name, q] of [
                ['subwindow-light.png', 'theme=light&chat=c-parent&preview=1'],
                ['subwindow-dark.png', 'theme=dark&chat=c-parent&preview=1'],
                ['subwindow-child-dark.png', 'theme=dark&chat=c-sub-1&preview=1'],
            ]) {
                const shot = await runChrome([
                    '--headless=new', '--disable-gpu', '--no-first-run', '--disable-extensions',
                    `--user-data-dir=${profile}`,
                    '--window-size=1280,800',
                    '--virtual-time-budget=4000',
                    `--screenshot=${join(screenshotDir, name)}`,
                    ...chromeFlags,
                    `http://127.0.0.1:${port}/fixture.html?${q}`,
                ])
                assert.equal(shot.code, 0, `screenshot ${name} failed: ${shot.err}`)
            }
        }
    } finally {
        server.close()
        await rm(profile, { recursive: true, force: true }).catch(() => {})
    }
})
