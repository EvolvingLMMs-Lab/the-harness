// The pages of the behavior tree, the blackboard and the memory in a real Chromium, in both themes and languages, with what the routes gave (tests/agent_page_samples.json).
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

import { inChromium, skip } from './chromium.mjs'

const { behavior_tree: tree, blackboard, memory } = JSON.parse(readFileSync(new URL('./agent_page_samples.json', import.meta.url), 'utf8')).rewritten
const inPage = (value) => JSON.stringify(value).replaceAll('<', '\\u003c')
const fixture = `<!doctype html><html lang="zh"><meta charset="utf-8">
<link rel="stylesheet" href="/archive/archive.css">
<link rel="stylesheet" href="/tokens.css">
<link rel="stylesheet" href="/app.css">
<style>html,body,.app{height:100%;margin:0;} #page{display:flex;height:100%;}</style>
<div class="app"><main id="page"></main></div>
<output id="result" hidden>RUNNING</output>
<script type="module">
import { mountMemory, mountTree } from '/js/agent_pages.js'
import { setLanguage } from '/js/i18n.js'
const page = document.querySelector('#page'), $ = (selector) => page.querySelector(selector)
const check = (condition, message) => { if (!condition) throw new Error(message) }
const answers = { '/api/agent/behavior_tree': ${inPage(tree)}, '/api/agent/blackboard': ${inPage(blackboard)}, '/api/agent/memory': ${inPage(memory)} }
window.fetch = async (url) => Response.json(answers[new URL(url, location.href).pathname] || {})
const app = { identity: { id: 'nova', name: 'Nova' } }
const shown = async (selector) => {
    for (let i = 0; i < 100 && !$(selector); i++) await new Promise((resolve) => setTimeout(resolve, 15))
    check($(selector), 'nothing is shown at ' + selector + ': ' + page.textContent.slice(0, 200))
}
const fits = (what) => {
    const body = $('.ag-body')
    check(body.scrollWidth <= body.clientWidth, what + ': wider than its page by ' + (body.scrollWidth - body.clientWidth))
    check(getComputedStyle(body).color !== getComputedStyle(document.body).backgroundColor, what + ': the text has the color of the page')
}
try {
    const asked = new URLSearchParams(location.search)
    const backgrounds = new Set()
    for (const theme of asked.has('theme') ? [asked.get('theme')] : ['light', 'dark']) {
        for (const language of ['en', 'zh']) {
            document.documentElement.dataset.theme = theme
            setLanguage(language)
            backgrounds.add(theme + getComputedStyle(document.body).backgroundColor)
            const what = theme + ', ' + language
            const pages = mountTree(app, page, 'tree')
            await shown('.ag-root')
            check(page.querySelectorAll('.ag-node, details[data-node]').length === answers['/api/agent/behavior_tree'].nodes.length, what + ': every node of the tree once')
            check(page.textContent.includes(language === 'zh' ? '唤醒模型' : 'Wake the model'), what + ': what a leaf does is in the language')
            check(!page.textContent.includes(language === 'zh' ? 'Wake the model' : '唤醒模型'), what + ': and in no other')
            fits(what + ', the tree')
            const branch = $('details[data-node]'), leaf = branch.querySelector('.ag-node')
            branch.querySelector('summary').click()
            check(!leaf.checkVisibility(), what + ': a node that is closed hides what it contains')
            await pages.refresh()
            check(!$('details[data-node]').open, what + ': and stays closed when the page is read again')
            $('[data-view="blackboard"]').click()
            await shown('.ag-board')
            check(page.querySelectorAll('.ag-board tbody tr').length === answers['/api/agent/blackboard'].items.length, what + ': every item of the blackboard')
            fits(what + ', the blackboard')
            mountMemory(app, page)
            await shown('.ag-records')
            check(page.querySelectorAll('.ag-rec').length === answers['/api/agent/memory'].records.length, what + ': every record')
            fits(what + ', the memory')
        }
    }
    check(asked.has('theme') || new Set([...backgrounds].map((one) => one.replace(/^(light|dark)/, ''))).size === 2, 'the two themes have one background')
    if (asked.has('page')) { asked.get('page') === 'memory' ? mountMemory(app, page) : mountTree(app, page, asked.get('page')) }
    document.querySelector('#result').textContent = 'PASS'
} catch (error) { document.querySelector('#result').textContent = 'FAIL: ' + error.stack }
</script>`

test('the tree, the blackboard and the memory show all they are given in both themes and languages', { skip }, async () => {
    const shots = Object.fromEntries(['light', 'dark'].flatMap((theme) => ['tree', 'blackboard', 'memory'].map((page) => [`agent-${page}-${theme}`, `theme=${theme}&page=${page}`])))
    assert.equal(await inChromium(fixture, { budget: 10_000, size: '760,820', shots }), 'PASS')
})
