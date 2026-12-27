import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'

globalThis.location = globalThis.location || { search: '' }
if (typeof globalThis.navigator === 'undefined') {
    globalThis.navigator = { language: 'en', platform: '' }
}

const __dirname = dirname(fileURLToPath(import.meta.url))
const {
    TARGET_SAMPLE_RATE,
    MAX_RECORDING_MS,
    downsampleFloat32,
    encodeFloat32Base64,
    computeRmsLevel,
    insertDictationAtSelection,
    mergeDictationDraft,
    formatElapsed,
    fmtSize,
    collectPublicContext,
    createShortcutGestureState,
    renderVoiceBarHtml,
} = await import('./voice.js')
const { SHORTCUTS } = await import('./keys.js')
const { icon } = await import('./icons.js')

describe('Voice DSP & encoding helpers', () => {
    it('downsamples 48 kHz mono Float32 PCM to 16 kHz and encodes exact little-endian base64', () => {
        const src = new Float32Array(4800)
        for (let i = 0; i < src.length; i++) src[i] = Math.sin((2 * Math.PI * 440 * i) / 48000) * 0.5
        const down = downsampleFloat32(src, 48000, TARGET_SAMPLE_RATE)
        assert.equal(down.length, 1600)
        assert.ok(computeRmsLevel(down) > 0.2)
        assert.equal(computeRmsLevel(new Float32Array(1600)), 0)

        const sample = new Float32Array([0.0, 0.5, -0.5, 1.0])
        const b64 = encodeFloat32Base64(sample)
        const raw = Buffer.from(b64, 'base64')
        assert.equal(raw.length, 16)
        assert.equal(raw.readFloatLE(0), 0.0)
        assert.equal(raw.readFloatLE(4), 0.5)
        assert.equal(raw.readFloatLE(8), -0.5)
        assert.equal(raw.readFloatLE(12), 1.0)
    })
})

describe('Voice draft merging & formatting', () => {
    it('preserves user draft, inserts at cursor, and avoids spaces after opening brackets', () => {
        assert.equal(mergeDictationDraft('', 'hello world'), 'hello world')
        assert.equal(mergeDictationDraft('你好', '世界'), '你好世界')
        assert.equal(mergeDictationDraft('hello', 'world'), 'hello world')
        assert.equal(mergeDictationDraft('hello', ', world'), 'hello, world')
        assert.equal(mergeDictationDraft('line 1\n', 'line 2'), 'line 1\nline 2')
        assert.equal(mergeDictationDraft('keep my draft', ''), 'keep my draft')
        assert.equal(mergeDictationDraft('(', 'test'), '(test')
        assert.equal(mergeDictationDraft('（', '测试'), '（测试')

        // Mid-draft cursor insertion preserves text before and after selection.
        const mid = insertDictationAtSelection('run tests', 'unit', 4, 4)
        assert.equal(mid.value, 'run unit tests')
        assert.equal(mid.cursor, 8)

        // Selection replacement inside parentheses adds no extraneous spaces.
        const br = insertDictationAtSelection('check (old) now', 'new', 7, 10)
        assert.equal(br.value, 'check (new) now')
        assert.equal(br.cursor, 10)

        // CJK mid-sentence insertion keeps tight CJK spacing.
        const zh = insertDictationAtSelection('请跑测试', '单元', 2, 2)
        assert.equal(zh.value, '请跑单元测试')
        assert.equal(zh.cursor, 4)
    })

    it('formats elapsed recording duration and model download sizes', () => {
        assert.equal(MAX_RECORDING_MS, 300000)
        assert.equal(formatElapsed(0), '0:00')
        assert.equal(formatElapsed(65000), '1:05')
        assert.equal(fmtSize(252684608), '241 MB')
        assert.equal(fmtSize(1241056), '1 MB')
    })
})

describe('Voice shortcut gestures (Auto / Hold / Toggle)', () => {
    it('supports tap-to-toggle and hold-to-talk in auto mode', () => {
        const g = createShortcutGestureState({ mode: 'auto', holdThresholdMs: 300 })
        // Short tap starts and stays recording on keyup.
        assert.equal(g.onKeyDown(1000, false), 'start')
        assert.equal(g.onKeyUp(1120, true), 'noop')
        // Second tap stops.
        assert.equal(g.onKeyDown(2000, true), 'stop')
        assert.equal(g.onKeyUp(2100, false), 'noop')

        // Long hold starts on keydown and stops on keyup.
        assert.equal(g.onKeyDown(3000, false), 'start')
        assert.equal(g.onKeyUp(3600, true), 'stop')
    })

    it('supports explicit hold and toggle modes', () => {
        const hold = createShortcutGestureState({ mode: 'hold' })
        assert.equal(hold.onKeyDown(100, false), 'start')
        assert.equal(hold.onKeyUp(150, true), 'stop')

        const tog = createShortcutGestureState({ mode: 'toggle' })
        assert.equal(tog.onKeyDown(100, false), 'start')
        assert.equal(tog.onKeyUp(900, true), 'noop')
        assert.equal(tog.onKeyDown(1000, true), 'stop')
    })
})

describe('Voice L4 public context & live bar rendering', () => {
    it('collects only public bot and mounted project folder names', () => {
        const terms = collectPublicContext({
            identity: { id: 'ghost-1', name: 'Alice' },
            life: {
                places: [
                    { kind: 'folder', title: 'folder · the-harness', folder: '/work/the-harness' },
                    { kind: 'browser', title: 'private tab' },
                ],
            },
        })
        assert.deepEqual(terms, ['Alice', 'ghost-1', 'the-harness'])
    })

    it('renders live waveform bar only for the active target', () => {
        assert.equal(renderVoiceBarHtml({ recording: false, stopping: false, targetId: null }, 'composer'), '')
        assert.equal(renderVoiceBarHtml({ recording: true, stopping: false, targetId: 'commons', partial: 'hi', level: 0.5, elapsedMs: 4000 }, 'composer'), '')
        const html = renderVoiceBarHtml({ recording: true, stopping: false, targetId: 'composer', partial: 'hello', level: 0.6, elapsedMs: 12000 }, 'composer')
        assert.match(html, /voice-wave/)
        assert.match(html, /hello/)
        assert.match(html, /0:12/)

        const prep = renderVoiceBarHtml({ recording: true, opening: true, stopping: false, targetId: 'composer', partial: '', level: 0.1, elapsedMs: 0 }, 'composer')
        assert.match(prep, /Preparing…/)
    })
})

describe('App voice wiring & Tauri microphone permissions contract', () => {
    it('registers Mod+Shift+D shortcut and mic icon', () => {
        const voiceShortcut = SHORTCUTS.find((s) => s.id === 'voice')
        assert.ok(voiceShortcut, 'voice shortcut must be registered in keys.js')
        assert.deepEqual(voiceShortcut.keys, ['mod+shift+d'])
        assert.match(icon('mic'), /<path d="M6 2\.5/)
    })

    it('wires voice controls into composer, commons, app, and macOS Tauri permissions', () => {
        const composerSrc = readFileSync(join(__dirname, 'composer.js'), 'utf8')
        const commonsSrc = readFileSync(join(__dirname, 'commons.js'), 'utf8')
        const appSrc = readFileSync(join(__dirname, 'app.js'), 'utf8')
        const voiceSrc = readFileSync(join(__dirname, 'voice.js'), 'utf8')
        const workletSrc = readFileSync(join(__dirname, 'voice-worklet.js'), 'utf8')
        const plist = readFileSync(join(__dirname, '..', '..', '..', 'shell', 'src-tauri', 'Info.plist'), 'utf8')
        const appEntitlements = readFileSync(join(__dirname, '..', '..', '..', 'shell', 'src-tauri', 'macos', 'app.entitlements'), 'utf8')
        const tauriConf = JSON.parse(readFileSync(join(__dirname, '..', '..', '..', 'shell', 'src-tauri', 'tauri.conf.json'), 'utf8'))

        assert.match(composerSrc, /data-act="voice-toggle"/)
        assert.match(composerSrc, /voice\.warmUp\(\)/)
        assert.match(composerSrc, /insertDictationAtSelection/)
        assert.match(commonsSrc, /data-act="commons-voice-toggle"/)
        assert.match(commonsSrc, /insertDictationAtSelection/)
        assert.match(appSrc, /keys\.bind\('voice'/)
        assert.match(appSrc, /voice\.cancelIfActive\(\)/)
        assert.match(appSrc, /section === 'voice'/)
        assert.match(appSrc, /voiceGesture\.reset\(\)/)
        assert.match(voiceSrc, /createGain\(\)/)
        assert.match(workletSrc, /registerProcessor\('harness-voice-capture'/)
        assert.match(plist, /NSMicrophoneUsageDescription/)
        assert.match(appEntitlements, /com\.apple\.security\.device\.audio-input/)
        assert.equal(tauriConf.bundle.macOS.entitlements, 'macos/app.entitlements')
    })
})
