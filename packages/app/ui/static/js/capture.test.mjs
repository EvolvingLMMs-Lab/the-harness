import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

globalThis.location ||= { search: '', origin: 'http://localhost', href: 'http://localhost/' }
globalThis.localStorage ||= { getItem: () => null, setItem() {}, removeItem() {} }
if (!globalThis.navigator) Object.defineProperty(globalThis, 'navigator', { value: { language: 'en', platform: 'Win32' }, configurable: true })

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const staticDir = path.resolve(__dirname, '..')
const rustCapturePath = path.resolve(staticDir, '..', '..', 'shell', 'src-tauri', 'src', 'capture.rs')

const {
    moved,
    region,
    resized,
    under,
    createMarkHistory,
    resolveCaptureTarget,
    clampTextInputPos,
} = await import('./capture.js')
const { canAttach } = await import('./composer.js')

describe('The region of a screenshot', () => {
    const area = { x: 100, y: 100, w: 200, h: 100 }

    it('is the same whichever corner it was drawn from, inside the picture, and not a click', () => {
        assert.deepEqual(region({ x: 300, y: 200, w: -200, h: -100 }, 1000, 800), area)
        assert.deepEqual(region({ x: -50, y: 700, w: 100, h: 300 }, 1000, 800), { x: 0, y: 700, w: 50, h: 100 })
        assert.equal(region({ x: 10, y: 10, w: 2, h: 300 }, 1000, 800), null)
    })

    it('is resized by the edges the handle holds, and turns over past the opposite one', () => {
        assert.deepEqual(resized(area, 'e', 50, 999, 1000, 800), { x: 100, y: 100, w: 250, h: 100 })
        assert.deepEqual(resized(area, 'nw', -20, 10, 1000, 800), { x: 80, y: 110, w: 220, h: 90 })
        assert.deepEqual(resized(area, 'w', 260, 0, 1000, 800), { x: 300, y: 100, w: 60, h: 100 })
        assert.equal(resized(area, 'w', 200, 0, 1000, 800), area)
    })

    it('keeps its size at the edge of the picture when it is moved', () => {
        assert.deepEqual(moved(area, 5000, -5000, 1000, 800), { x: 800, y: 0, w: 200, h: 100 })
    })

    it('is for a click the front window at the point, cut at the screen, else the whole screen', () => {
        const windows = [[-50, 0, 200, 200], [0, 0, 600, 600]]
        assert.deepEqual(under({ x: 20, y: 20 }, windows, 1000, 800), { x: 0, y: 0, w: 150, h: 200 })
        assert.deepEqual(under({ x: 300, y: 20 }, windows, 1000, 800), { x: 0, y: 0, w: 600, h: 600 })
        assert.deepEqual(under({ x: 900, y: 700 }, windows, 1000, 800), { x: 0, y: 0, w: 1000, h: 800 })
    })
})

describe('A3.3 Canvas annotation history, target routing, and bounds', () => {
    it('createMarkHistory supports 5 tools, undo/redo, undoable clear, and redo invalidation on push', () => {
        const h = createMarkHistory()
        assert.deepEqual(h.marks, [])
        assert.equal(h.canUndo, false)
        assert.equal(h.canRedo, false)
        assert.equal(h.canClear, false)
        assert.equal(h.clear(), false)

        const five = [
            { tool: 'rect', color: '#f04747', scale: 1, points: [{ x: 10, y: 10 }, { x: 80, y: 60 }] },
            { tool: 'arrow', color: '#f5b83d', scale: 1, points: [{ x: 20, y: 20 }, { x: 90, y: 40 }] },
            { tool: 'pen', color: '#3ba55d', scale: 1, points: [{ x: 1, y: 1 }, { x: 4, y: 5 }, { x: 9, y: 8 }] },
            { tool: 'text', color: '#3d8bf5', scale: 1, points: [{ x: 30, y: 30 }], text: 'hello' },
            { tool: 'mosaic', color: '#ffffff', scale: 1, points: [{ x: 40, y: 40 }, { x: 100, y: 100 }] },
        ]
        for (const m of five) h.push(m)
        assert.equal(h.marks.length, 5)
        assert.deepEqual(h.marks.map(m => m.tool), ['rect', 'arrow', 'pen', 'text', 'mosaic'])
        assert.equal(h.canUndo, true)
        assert.equal(h.canRedo, false)
        assert.equal(h.canClear, true)

        // Undo one by one
        for (let i = 4; i >= 0; i--) {
            assert.equal(h.undo(), true)
            assert.equal(h.marks.length, i)
        }
        assert.equal(h.canUndo, false)
        assert.equal(h.canRedo, true)
        assert.equal(h.canClear, false)
        assert.equal(h.undo(), false)

        // Redo all five back
        for (let i = 1; i <= 5; i++) {
            assert.equal(h.redo(), true)
            assert.equal(h.marks.length, i)
        }
        assert.equal(h.canRedo, false)
        assert.deepEqual(h.marks.map(m => m.tool), ['rect', 'arrow', 'pen', 'text', 'mosaic'])

        // Clear all annotations as one undoable step
        assert.equal(h.clear(), true)
        assert.equal(h.marks.length, 0)
        assert.equal(h.canClear, false)
        assert.equal(h.canUndo, true)
        assert.equal(h.canRedo, false)

        // Ctrl+Z recovers everything cleared
        assert.equal(h.undo(), true)
        assert.equal(h.marks.length, 5)
        assert.equal(h.canClear, true)
        assert.equal(h.canRedo, true)

        // Ctrl+Y clears again
        assert.equal(h.redo(), true)
        assert.equal(h.marks.length, 0)
        assert.equal(h.canClear, false)
        assert.equal(h.canRedo, false)

        // Undo back to 5, then push a new mark -> invalidates redo stack
        assert.equal(h.undo(), true)
        assert.equal(h.canRedo, true)
        h.push({ tool: 'rect', color: '#111111', scale: 1, points: [{ x: 0, y: 0 }, { x: 10, y: 10 }] })
        assert.equal(h.marks.length, 6)
        assert.equal(h.canRedo, false)
    })

    it('resolveCaptureTarget routes Talk, Workspace, and copy-only across pages and focus states', () => {
        assert.equal(resolveCaptureTarget({ page: 'messages', focused: true, hidden: false, hasTalkThread: true, canWorkAttach: false }), 'talk')
        assert.equal(resolveCaptureTarget({ page: 'messages', focused: true, hidden: false, hasTalkThread: false, canWorkAttach: true }), 'copy-only')
        assert.equal(resolveCaptureTarget({ page: 'work', focused: true, hidden: false, hasTalkThread: true, canWorkAttach: true }), 'work')
        assert.equal(resolveCaptureTarget({ page: 'work', focused: true, hidden: false, hasTalkThread: true, canWorkAttach: false }), 'copy-only')
        for (const page of ['calendar', 'moments', 'customize']) {
            assert.equal(resolveCaptureTarget({ page, focused: true, hidden: false, hasTalkThread: true, canWorkAttach: true }), 'copy-only')
        }
        // Unfocused or hidden window never inserts into background sessions
        assert.equal(resolveCaptureTarget({ page: 'messages', focused: false, hidden: false, hasTalkThread: true, canWorkAttach: true }), 'copy-only')
        assert.equal(resolveCaptureTarget({ page: 'work', focused: false, hidden: false, hasTalkThread: true, canWorkAttach: true }), 'copy-only')
        assert.equal(resolveCaptureTarget({ page: 'messages', focused: true, hidden: true, hasTalkThread: true, canWorkAttach: true }), 'copy-only')
        assert.equal(resolveCaptureTarget({ page: 'work', focused: true, hidden: true, hasTalkThread: true, canWorkAttach: true }), 'copy-only')
    })

    it('clampTextInputPos keeps text inputs inside viewport edges', () => {
        assert.deepEqual(clampTextInputPos(200, 150, 1440, 900), { x: 200, y: 150 })
        const nearRightBottom = clampTextInputPos(1435, 895, 1440, 900)
        assert.ok(nearRightBottom.x >= 8 && nearRightBottom.x + 156 <= 1440)
        assert.ok(nearRightBottom.y >= 8 && nearRightBottom.y + 36 <= 900)
        const negative = clampTextInputPos(-40, -15, 960, 760)
        assert.deepEqual(negative, { x: 8, y: 8 })
    })

    it('composer.canAttach excludes Commons, Settings overlay, and missing identity', () => {
        assert.equal(canAttach({ view: 'chat', section: null, identity: { id: 'p1' } }), true)
        assert.equal(canAttach({ view: 'commons', section: null, identity: { id: 'p1' } }), false)
        assert.equal(canAttach({ view: 'chat', section: 'general', identity: { id: 'p1' } }), false)
        assert.equal(canAttach({ view: 'chat', section: null, identity: { id: '' } }), false)
        assert.equal(canAttach({ view: 'messages', section: null, identity: { id: 'p1' } }), false)
    })

    it('enforces capture.css zero hex colors, full 5-tool toolbar, cross-page wiring, and Rust hide_main parity', () => {
        const captureCss = fs.readFileSync(path.join(staticDir, 'capture.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
        const hexMatches = captureCss.match(/#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b/g) || []
        assert.deepEqual(hexMatches, [], 'capture.css must not contain hardcoded hex colors')

        const captureSrc = fs.readFileSync(path.join(__dirname, 'capture.js'), 'utf8')
        for (const tool of ['rect', 'arrow', 'pen', 'text', 'mosaic']) {
            assert.match(captureSrc, new RegExp(`\\['${tool}'`), `capture.js must define tool ${tool}`)
        }
        const colorsMatch = captureSrc.match(/const COLORS = \[([^\]]+)\]/)
        assert.ok(colorsMatch, 'capture.js must define COLORS palette')
        assert.equal(colorsMatch[1].split(',').length, 6, 'capture.js must provide 6 annotation colors')
        for (const action of ['undo', 'redo', 'clear', 'cancel', 'copy', 'insert']) {
            assert.match(captureSrc, new RegExp(`data-do="${action}"`), `capture.js toolbar must include data-do="${action}"`)
        }
        assert.match(captureSrc, /hideMain:\s*!!hideMain/)

        const shellSrc = fs.readFileSync(path.join(__dirname, 'unified_shell.js'), 'utf8')
        assert.match(shellSrc, /capture\.hideMain/)
        assert.match(shellSrc, /connect\(screenshot,/)
        assert.match(shellSrc, /resolveCaptureTarget\(/)
        assert.match(shellSrc, /composer\.attachFiles\(app,\s*\[file\]\)/)
        assert.match(shellSrc, /talk\.attachScreenshot\(file\)/)
        assert.match(shellSrc, /composer\.setCaptureShortcutAvailable\?\.\(false\)/)
        assert.match(shellSrc, /talk\.setCaptureShortcutAvailable\?\.\(false\)/)

        const appSrc = fs.readFileSync(path.join(__dirname, 'app.js'), 'utf8')
        assert.match(appSrc, /on\('capture',\s*\(\)\s*=>\s*app\.shell\?\.screenshot\?\.\(\)\)/)

        const talkSrc = fs.readFileSync(path.join(__dirname, 'talk.js'), 'utf8')
        assert.equal(talkSrc.includes('connect('), false, 'talk.js must not duplicate capture connect()')

        const rustSrc = fs.readFileSync(rustCapturePath, 'utf8')
        assert.match(rustSrc, /restore_main:\s*bool/)
        assert.match(rustSrc, /hide_main:\s*Option<bool>/)
        assert.match(rustSrc, /pub fn start\(_:\s*&AppHandle,\s*_:\s*Url,\s*_:\s*bool,\s*_:\s*&str,\s*_:\s*&str,\s*_:\s*bool\)/)
    })
})
