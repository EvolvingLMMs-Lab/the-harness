// The scales in tokens.css are the only sizes a rule may use, so a page cannot drift from the rest.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { when, setLanguage } from './i18n.js'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const sheets = fs.readdirSync(root).filter((f) => f.endsWith('.css') && f !== 'tokens.css')
const rules = sheets.flatMap((file) => [...fs.readFileSync(path.join(root, file), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
    .matchAll(/([^{}]*)\{([^{}]*)\}/g)].map((m) => ({ file, selector: m[1].trim(), body: m[2] })))
const found = (test) => rules.flatMap((r) => r.body.split(';').filter((d) => test(d.trim(), r)).map((d) => `${r.file}: ${r.selector} {${d.trim()}}`))

test('type sizes, corners and quick transitions come from the shared scales', () => {
    // Labels of the behavior tree are in canvas units: they zoom with the canvas.
    const canvas = (r) => /\.st-/.test(r.selector)
    assert.deepEqual(found((d, r) => !canvas(r) && /^font-size:.*\dpx/.test(d)), [])
    assert.deepEqual(found((d, r) => !canvas(r) && /^font:\s*(?:\w+ )*[\d.]+px/.test(d)), [])
    assert.deepEqual(found((d) => /^border(-\w+){0,2}-radius:.*[\d.]+px/.test(d)), [])
    assert.deepEqual(found((d) => /^transition:.*(?<![\d.])0?\.[012]\d*s/.test(d)), [])
})

test('every font stack names a Chinese face before its generic family', () => {
    const tokens = fs.readFileSync(path.join(root, 'tokens.css'), 'utf8')
    for (const name of ['--ar-display', '--ar-body', '--ar-mono']) {
        assert.match(tokens, new RegExp(`${name}:[^;]*var\\(--ar-cjk\\), (sans-serif|monospace);`))
    }
})

test('no sheet swaps the shared scrollbar for the native one', () => {
    assert.deepEqual(found((d) => /^scrollbar-(width: *thin|color)/.test(d)), [])
})

test('a time reads the same way everywhere', () => {
    globalThis.document ||= { documentElement: {} }
    setLanguage('zh')
    const now = new Date(2026, 11, 22, 18, 30), at = (...a) => new Date(...a) / 1000
    assert.equal(when(at(2026, 11, 22, 17, 59), { now }), '17:59')
    assert.equal(when(at(2026, 11, 21, 17, 59), { now }), '昨天 17:59')
    assert.equal(when(at(2026, 11, 23, 9, 0), { now }), '明天 09:00')
    assert.equal(when(at(2026, 10, 3, 9, 0), { now }), '11月3日 09:00')
    assert.equal(when(at(2025, 11, 31, 9, 0), { now, brief: true }), '2025年12月31日')
    assert.equal(when(at(2026, 11, 22, 18, 30), { now, age: true }), '刚刚')
    assert.equal(when(at(2026, 11, 22, 17, 59), { now, age: true }), '31 分钟前')
    assert.equal(when(at(2026, 11, 21, 17, 59), { now, age: true, brief: true }), '昨天')
    assert.equal(when(0), '')
})
