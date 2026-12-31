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

test('A2.1/A6.2: all v2 stylesheets contain zero hardcoded hex colors', () => {
    const v2Sheets = [
        'unified_shell.css',
        'talk.css',
        'moments.css',
        'modules_workbench.css',
        'partner_studio.css',
        'capture.css',
    ]
    const violations = []
    for (const file of v2Sheets) {
        const raw = fs.readFileSync(path.join(root, file), 'utf8')
        const stripped = raw.replace(/\/\*[\s\S]*?\*\//g, '')
        const hexMatches = stripped.match(/#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b/g) || []
        if (hexMatches.length) violations.push(`${file}: ${hexMatches.join(', ')}`)
    }
    assert.deepEqual(violations, [])
})

test('A2.1/A6.2: tokens.css declares core shell geometry tokens, --swatch-wheel, and light/dark --on-accent', () => {
    const tokens = fs.readFileSync(path.join(root, 'tokens.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
    const rootBlock = tokens.match(/:root\s*\{([^}]*)\}/)?.[1] || ''
    const lightBlock = tokens.match(/:root\[data-theme="light"\]\s*\{([^}]*)\}/)?.[1] || ''

    assert.match(rootBlock, /--rail-w:\s*60px;/)
    assert.match(rootBlock, /--side-width:\s*232px;/)
    assert.match(rootBlock, /--stage-gap:\s*8px;/)
    assert.match(rootBlock, /--stage-radius:\s*var\(--r-lg\);/)
    assert.match(rootBlock, /--on-accent:\s*var\(--ar-bg\);/)
    assert.match(rootBlock, /--side-drawer-shadow:\s*[^;]+;/)
    assert.match(rootBlock, /--swatch-wheel:\s*conic-gradient\([^;]+\);/)
    assert.match(lightBlock, /--on-accent:\s*#ffffff;/i)
    assert.match(lightBlock, /--side-drawer-shadow:\s*[^;]+;/)
})

test('A2.1: primary button (--on-accent on --ar-accent) contrast exceeds WCAG 4.5:1 in dark and light themes', () => {
    const parseVars = (css, selectorRe) => {
        const stripped = css.replace(/\/\*[\s\S]*?\*\//g, '')
        const vars = {}
        for (const m of stripped.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
            if (!selectorRe.test(m[1].trim())) continue
            for (const decl of m[2].split(';')) {
                const kv = decl.match(/^\s*(--[a-z0-9-]+)\s*:\s*(.+?)\s*$/i)
                if (kv) vars[kv[1]] = kv[2]
            }
        }
        return vars
    }
    const resolveVar = (vars, name, depth = 0) => {
        assert.ok(depth < 8, `cyclic CSS var ${name}`)
        const raw = vars[name]
        assert.ok(raw, `missing CSS var ${name}`)
        const m = raw.match(/^var\(\s*(--[a-z0-9-]+)\s*\)$/i)
        return m ? resolveVar(vars, m[1], depth + 1) : raw
    }
    const luminance = (hex) => {
        const clean = hex.trim().replace(/^#/, '')
        const full = clean.length === 3 ? clean.split('').map((c) => c + c).join('') : clean
        assert.equal(full.length, 6, `expected 6-digit hex, got ${hex}`)
        const channels = [0, 2, 4].map((i) => {
            const s = parseInt(full.slice(i, i + 2), 16) / 255
            return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
        })
        return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
    }
    const contrast = (fg, bg) => {
        const l1 = luminance(fg)
        const l2 = luminance(bg)
        return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05)
    }

    const archiveCss = fs.readFileSync(path.join(root, 'archive', 'archive.css'), 'utf8')
    const tokensCss = fs.readFileSync(path.join(root, 'tokens.css'), 'utf8')

    // index.html loads archive.css first, then tokens.css overrides local tokens.
    const darkVars = {
        ...parseVars(archiveCss, /^:root$/),
        ...parseVars(tokensCss, /^:root$/),
    }
    const lightVars = {
        ...darkVars,
        ...parseVars(archiveCss, /:root\[data-theme="light"\]/),
        ...parseVars(tokensCss, /:root\[data-theme="light"\]/),
    }

    const darkFg = resolveVar(darkVars, '--on-accent')
    const darkBg = resolveVar(darkVars, '--ar-accent')
    const lightFg = resolveVar(lightVars, '--on-accent')
    const lightBg = resolveVar(lightVars, '--ar-accent')

    assert.equal(darkFg.toLowerCase(), '#09121d')
    assert.equal(darkBg.toLowerCase(), '#69e5f3')
    assert.equal(lightFg.toLowerCase(), '#ffffff')
    assert.equal(lightBg.toLowerCase(), '#06667e')

    const darkRatio = contrast(darkFg, darkBg)
    const lightRatio = contrast(lightFg, lightBg)
    assert.ok(darkRatio > 4.5, `dark primary button contrast ${darkRatio.toFixed(2)} must exceed 4.5`)
    assert.ok(lightRatio > 4.5, `light primary button contrast ${lightRatio.toFixed(2)} must exceed 4.5`)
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
