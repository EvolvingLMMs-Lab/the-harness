import assert from 'node:assert/strict'
import { execFile } from 'node:child_process'
import fs from 'node:fs'
import http from 'node:http'
import os from 'node:os'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { promisify } from 'node:util'

const execFileAsync = promisify(execFile)
const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const STATIC_DIR = path.join(REPO_ROOT, 'packages', 'app', 'ui', 'static')

globalThis.location ??= { origin: 'http://127.0.0.1', search: '' }
globalThis.window ??= { location: globalThis.location }
globalThis.document ??= { documentElement: { lang: 'zh' } }

const i18n = await import(pathToFileURL(path.join(STATIC_DIR, 'js', 'i18n.js')).href)

test('treeNodeLabel resolves bilingual SSOT labels cleanly in zh and en and falls back for custom nodes', () => {
    const builtinNode = {
        name: 'context_assembly',
        about: 'Plane 2: working memory, exposure-gated cross-place experience, and shadow habits assembly',
        label: { zh: '上下文装配', en: 'Context assembly' },
    }
    const compiledNode = {
        name: 'auto_git_sync_and_cleanup_harness_policy',
        about: 'compiled skill reflex git_sync_and_cleanup for folder.changed in harness-policy',
        label: {
            zh: '自动技能 · git_sync_and_cleanup (folder.changed · harness-policy)',
            en: 'Auto skill · git_sync_and_cleanup (folder.changed · harness-policy)',
        },
    }
    const customNode = {
        name: 'ctx_ship_pr',
        about: 'ship_pr -> mount repo PR rules',
    }

    i18n.setLanguage('zh')
    assert.equal(i18n.treeNodeLabel(builtinNode), '上下文装配')
    assert.equal(i18n.treeNodeLabel(compiledNode), '自动技能 · git_sync_and_cleanup (folder.changed · harness-policy)')
    assert.equal(i18n.treeNodeLabel(customNode), 'ship_pr -> mount repo PR rules')

    i18n.setLanguage('en')
    assert.equal(i18n.treeNodeLabel(builtinNode), 'Context assembly')
    assert.equal(i18n.treeNodeLabel(compiledNode), 'Auto skill · git_sync_and_cleanup (folder.changed · harness-policy)')
    assert.equal(i18n.treeNodeLabel(customNode), 'ship_pr -> mount repo PR rules')
})

test('real Chromium light + dark rendering of unified Chinese Behavior Tree labels', async (t) => {
    const chrome = process.env.HARNESS_TEST_CHROME
        || (process.platform === 'win32' ? 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe' : '')
    if (!chrome || !fs.existsSync(chrome)) {
        t.skip('Chrome binary not available')
        return
    }
    const MIME = {
        '.html': 'text/html; charset=utf-8',
        '.css': 'text/css; charset=utf-8',
        '.js': 'text/javascript; charset=utf-8',
        '.svg': 'image/svg+xml',
    }
    const server = http.createServer((req, res) => {
        const urlPath = (req.url || '/').split('?')[0]
        if (urlPath === '/bt-test.html') {
            res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' })
            res.end(`<!doctype html><html lang="zh"><head><meta charset="utf-8">
<link rel="stylesheet" href="/archive/archive.css">
<link rel="stylesheet" href="/tokens.css">
<link rel="stylesheet" href="/app.css">
<style>body{margin:0;padding:18px;background:var(--ar-bg);color:var(--ar-fg);} .cu-tree{max-width:460px;margin:0 auto;border:1px solid var(--ar-line);border-radius:10px;padding:8px;background:var(--ar-surface);}</style>
</head><body><div class="cu-tree" id="tree"></div>
<script type="module">
import { setLanguage, treeNodeLabel, esc } from '/js/i18n.js';
const params = new URLSearchParams(location.search);
document.documentElement.dataset.theme = params.get('theme') || 'light';
setLanguage('zh');
const nodes = [
  { name: 'root', kind: 'parallel', label: { zh: '行为树根', en: 'Behavior tree root' }, depth: 0 },
  { name: 'safety', kind: 'selector', label: { zh: '安全门控', en: 'Safety guardrails' }, depth: 1 },
  { name: 'context_assembly', kind: 'parallel', about: 'Plane 2: ...', label: { zh: '上下文装配', en: 'Context assembly' }, depth: 1 },
  { name: 'experience_context', kind: 'selector', about: 'exposure-gated ...', label: { zh: '经历与承诺上下文', en: 'Experience and commitments' }, depth: 2 },
  { name: 'dispatch', kind: 'selector', label: { zh: '事件调度', en: 'Event dispatch' }, depth: 1 },
  { name: 'self_maintenance', kind: 'parallel', about: 'Plane 4: ...', label: { zh: '自主维护', en: 'Self-maintenance' }, depth: 1 },
  { name: 'experience_curation', kind: 'leaf', about: 'uncurated ...', label: { zh: '经历摘要归整', en: 'Experience curation' }, depth: 2 },
  { name: 'auto_git_sync_and_cleanup_harness_policy', kind: 'leaf', about: 'compiled skill reflex ...', label: { zh: '自动技能 · git_sync_and_cleanup (folder.changed · harness-policy)', en: 'Auto skill · git_sync_and_cleanup (folder.changed · harness-policy)' }, depth: 2 },
];
const glyph = { selector: '?', sequence: '→', parallel: '⇉', leaf: '•' };
document.getElementById('tree').innerHTML = nodes.map((n) =>
  '<div class="bt-row" style="padding-left:' + (8 + n.depth * 18) + 'px">'
  + '<span class="bt-ord">' + glyph[n.kind] + '</span>'
  + '<span class="bt-name">' + esc(treeNodeLabel(n)) + '</span>'
  + '</div>'
).join('');
const text = document.getElementById('tree').innerText;
document.title = JSON.stringify({
  count: document.querySelectorAll('.bt-row').length,
  hasPlane: /Plane [24]/i.test(text),
  hasCompiledRaw: /compiled skill reflex/i.test(text),
  hasParens: /\\(Parallel\\)|\\(Selector\\)/.test(text),
  overflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth,
  bg: getComputedStyle(document.body).backgroundColor,
});
</script></body></html>`)
            return
        }
        const full = path.resolve(STATIC_DIR, urlPath.replace(/^\/+/, ''))
        if (!full.startsWith(STATIC_DIR) || !fs.existsSync(full)) {
            res.writeHead(404); res.end('not found'); return
        }
        res.writeHead(200, { 'Content-Type': MIME[path.extname(full)] || 'application/octet-stream' })
        fs.createReadStream(full).pipe(res)
    })
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    try {
        const { port } = server.address()
        const shotDir = process.env.HARNESS_UI_SHOT_DIR || os.tmpdir()
        for (const theme of ['light', 'dark']) {
            const url = `http://127.0.0.1:${port}/bt-test.html?theme=${theme}`
            const { stdout } = await execFileAsync(chrome, [
                '--headless=new', '--disable-gpu', '--no-sandbox',
                '--window-size=600,480', '--virtual-time-budget=2000',
                '--dump-dom', url,
            ], { timeout: 20000 })
            const m = JSON.parse(stdout.match(/<title>([^<]+)<\/title>/)[1].replaceAll('&quot;', '"'))
            assert.equal(m.count, 8)
            assert.equal(m.hasPlane, false)
            assert.equal(m.hasCompiledRaw, false)
            assert.equal(m.hasParens, false)
            assert.ok(m.overflowX <= 0)
            if (theme === 'dark') assert.notEqual(m.bg, 'rgb(255, 255, 255)')
            const shotPath = path.join(shotDir, `bt-labels-${theme}.png`)
            await execFileAsync(chrome, [
                '--headless=new', '--disable-gpu', '--no-sandbox',
                '--window-size=600,480', '--virtual-time-budget=2000',
                `--screenshot=${shotPath}`, url,
            ], { timeout: 20000 })
            assert.ok(fs.existsSync(shotPath) && fs.statSync(shotPath).size > 2000)
        }
    } finally {
        server.closeAllConnections?.()
        server.close()
    }
})
