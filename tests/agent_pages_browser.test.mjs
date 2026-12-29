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
import { mountMemory } from '/js/agent_pages.js'
import { mountTree } from '/js/tree_page.js'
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
    const body = $('.ag-body:not([hidden])')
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
            const nodes = answers['/api/agent/behavior_tree'].nodes.length
            const pages = mountTree(app, page, 'canvas')
            await shown('.st-svg')
            $('[data-bt-focus="all"]').click()
            if ($('[data-bt-fold-all]').textContent === (language === 'zh' ? '展开' : 'Expand')) $('[data-bt-fold-all]').click()
            check(page.querySelectorAll('[data-bt-node]').length === nodes, what + ': every node of the tree is drawn once')
            check(page.textContent.includes(language === 'zh' ? '唤醒模型' : 'Wake the model'), what + ': what a leaf does is in the language')
            check(!page.textContent.includes(language === 'zh' ? 'Wake the model' : '唤醒模型'), what + ': and in no other')
            const stage = $('.bt-stage').getBoundingClientRect()
            $('[data-bt-fit]').click()
            await new Promise((resolve) => setTimeout(resolve, 400)) // the camera moves there
            for (const node of page.querySelectorAll('[data-bt-node]')) {
                const at = node.getBoundingClientRect()
                check(at.left >= stage.left - 1 && at.right <= stage.right + 1 && at.top >= stage.top - 1 && at.bottom <= stage.bottom + 1, what + ': a node is outside of the stage when all of it is to be seen: ' + node.dataset.btNode)
            }
            pages.show('list')
            await shown('.bt-row')
            const root = $('[data-bt-open]')
            check(page.querySelectorAll('.bt-row').length === nodes, what + ': every node is in the list')
            root.click()
            check(page.querySelectorAll('.bt-row').length === 1, what + ': a node that is closed hides what it contains')
            await pages.refresh()
            check(page.querySelectorAll('.bt-row').length === 1, what + ': and stays closed when the page is read again')
            $('[data-bt-view="blackboard"]').click()
            await shown('.bt-board tbody tr')
            check(page.querySelectorAll('.bt-board tbody tr').length === answers['/api/agent/blackboard'].items.length, what + ': every item of the blackboard')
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
    const shots = Object.fromEntries(['light', 'dark'].flatMap((theme) => ['canvas', 'blackboard', 'memory'].map((page) => [`agent-${page}-${theme}`, `theme=${theme}&page=${page}`])))
    assert.equal(await inChromium(fixture, { budget: 10_000, size: '1000,820', shots }), 'PASS')
})
