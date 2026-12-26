// Shared voice dictation controller for Main Chat (composer.js) and Commons (commons.js).
//
// Captures 16 kHz mono Float32 PCM via WebAudio AudioWorklet (with ScriptProcessor fallback),
// streams 200 ms frames to /api/voice/stream (or posts /api/voice/transcribe in cloud mode),
// supports hover/focus pre-warming, single-step first-download confirmation, typing while
// recording, Auto/Hold/Toggle Mod+Shift+D shortcut gestures, and 5-minute max cap.
import { esc, tt } from './i18n.js'
import { get, post, failed } from './api.js'
import { toast, said, dialog, closeDialog } from './ui.js'
import { icon } from './icons.js'

export const TARGET_SAMPLE_RATE = 16000
export const MAX_RECORDING_MS = 5 * 60 * 1000 // 5 minutes
export const HOLD_THRESHOLD_MS = 320
const WARM_COOLDOWN_MS = 15_000
const WORKLET_URL = '/static/js/voice-worklet.js'

// ── Pure testable DSP, draft-merging, and shortcut gesture helpers ──

export function downsampleFloat32(samples, fromRate, toRate = TARGET_SAMPLE_RATE) {
    if (!samples || !samples.length) return new Float32Array(0)
    if (!fromRate || fromRate === toRate) return new Float32Array(samples)
    const ratio = fromRate / toRate
    const outLen = Math.max(1, Math.round(samples.length / ratio))
    const out = new Float32Array(outLen)
    const last = samples.length - 1
    for (let i = 0; i < outLen; i++) {
        const pos = i * ratio
        const idx = Math.floor(pos)
        if (idx >= last) out[i] = samples[last]
        else out[i] = samples[idx] + (samples[idx + 1] - samples[idx]) * (pos - idx)
    }
    return out
}

export function encodeFloat32Base64(samples) {
    const view = new Uint8Array(samples.buffer, samples.byteOffset, samples.byteLength)
    let bin = ''
    const step = 0x8000
    for (let i = 0; i < view.length; i += step) {
        const sub = view.subarray(i, Math.min(view.length, i + step))
        bin += String.fromCharCode(...sub)
    }
    if (typeof btoa === 'function') return btoa(bin)
    return Buffer.from(view).toString('base64')
}

export function computeRmsLevel(samples) {
    if (!samples || !samples.length) return 0
    let sum = 0
    for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i]
    const rms = Math.sqrt(sum / samples.length)
    // Gentle perceptual scaling for 5-bar waveform meter.
    return Math.max(0, Math.min(1, rms * 4.5))
}

const CJK_RE = /[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]/
const OPEN_BRACKET_RE = /[([{（《【「『]$/
const CLOSE_OR_PUNCT_RE = /^[,.;:!?，。！？；：、)\]}>）》】」』]/

export function insertDictationAtSelection(existingDraft, transcript, selStart = null, selEnd = null) {
    const base = String(existingDraft || '')
    const add = String(transcript || '').trim()
    const rawStart = typeof selStart === 'number' && Number.isFinite(selStart) ? selStart : base.length
    const rawEnd = typeof selEnd === 'number' && Number.isFinite(selEnd) ? selEnd : rawStart
    const start = Math.max(0, Math.min(base.length, rawStart))
    const end = Math.max(start, Math.min(base.length, rawEnd))
    if (!add) return { value: base, cursor: end }
    if (!base.trim()) return { value: add, cursor: add.length }

    const before = base.slice(0, start)
    const after = base.slice(end)
    const beforeTrim = before.replace(/[ \t]+$/, '')
    const last = beforeTrim[beforeTrim.length - 1] || ''
    const first = add[0] || ''

    let leadPad = ''
    if (before.length > 0 && !/\s$/.test(before)) {
        if (!OPEN_BRACKET_RE.test(beforeTrim) && !(CJK_RE.test(last) && CJK_RE.test(first)) && !CLOSE_OR_PUNCT_RE.test(first)) {
            leadPad = ' '
        }
    }

    let trailPad = ''
    const addLast = add[add.length - 1] || ''
    const afterFirst = after[0] || ''
    if (after.length > 0 && !/^\s/.test(after)) {
        if (!CLOSE_OR_PUNCT_RE.test(afterFirst) && !(CJK_RE.test(addLast) && CJK_RE.test(afterFirst))) {
            trailPad = ' '
        }
    }

    const prefix = before + leadPad + add
    return { value: prefix + trailPad + after, cursor: prefix.length }
}

export function mergeDictationDraft(existingDraft, transcript) {
    const base = String(existingDraft || '')
    const add = String(transcript || '').trim()
    if (!add) return base
    const trimmed = base.replace(/[ \t]+$/, '')
    return insertDictationAtSelection(trimmed, add, trimmed.length, trimmed.length).value
}

export function formatElapsed(ms) {
    const totalSec = Math.max(0, Math.floor((ms || 0) / 1000))
    const m = Math.floor(totalSec / 60)
    const s = totalSec % 60
    return `${m}:${String(s).padStart(2, '0')}`
}

export function fmtSize(bytes) {
    const n = Number(bytes || 0)
    if (!Number.isFinite(n) || n <= 0) return ''
    if (n >= 1024 ** 3) return `${(n / 1024 ** 3).toFixed(1)} GB`
    if (n >= 1024 ** 2) return `${Math.round(n / 1024 ** 2)} MB`
    return `${Math.round(n / 1024)} KB`
}

// L4-safe public context: only active bot name and mounted project folder labels.
// Never reads private memory or workspace file contents.
export function collectPublicContext(app) {
    const terms = []
    const seen = new Set()
    const push = (raw) => {
        const s = String(raw || '').trim()
        if (!s || s.length < 2 || s.length > 64) return
        const k = s.toLowerCase()
        if (seen.has(k)) return
        seen.add(k)
        terms.push(s)
    }
    if (app && app.identity) {
        push(app.identity.name)
        push(app.identity.id)
    }
    const places = (app && app.life && Array.isArray(app.life.places)) ? app.life.places : []
    for (const p of places) {
        if (!p || p.kind !== 'folder') continue
        push(String(p.title || '').replace(/^folder\s*·\s*/i, ''))
        if (p.folder) {
            const seg = String(p.folder).replace(/[\\/]+$/, '').split(/[\\/]/).pop()
            push(seg)
        }
    }
    return terms.slice(0, 24)
}

export function createShortcutGestureState({ mode = 'auto', holdThresholdMs = HOLD_THRESHOLD_MS } = {}) {
    let downAt = 0
    let pressed = false
    let startedOnDown = false

    return {
        onKeyDown(now, isRecording) {
            if (pressed) return 'noop'
            pressed = true
            downAt = now
            if (mode === 'hold') {
                if (!isRecording) { startedOnDown = true; return 'start' }
                return 'noop'
            }
            if (mode === 'toggle') {
                startedOnDown = !isRecording
                return isRecording ? 'stop' : 'start'
            }
            // auto: if idle, start immediately (tap toggles on, hold releases to stop); if active, stop.
            if (isRecording) {
                startedOnDown = false
                return 'stop'
            }
            startedOnDown = true
            return 'start'
        },
        onKeyUp(now, isRecording) {
            if (!pressed) return 'noop'
            const heldMs = Math.max(0, now - downAt)
            const wasStart = startedOnDown
            pressed = false
            startedOnDown = false
            if (!isRecording) return 'noop'
            if (mode === 'hold') return 'stop'
            if (mode === 'auto' && wasStart && heldMs >= holdThresholdMs) return 'stop'
            return 'noop'
        },
        reset() {
            pressed = false
            downAt = 0
            startedOnDown = false
        },
    }
}

// ── Shared runtime state ──

let statusCache = null
let available = false
let lastWarmAt = 0
let preparing = false

// Active recording session (at most one across the whole app).
let active = null
// {
//   target: { id, getInput, onInsert, onSend, renderBar, renderButton },
//   app, destination, streamId, startedAt, level, partial,
//   audioCtx, mediaStream, sourceNode, workletNode, scriptNode,
//   pcmChunks, feedQueue, feeding, maxTimer, tickTimer,
//   stopping, canceled,
// }

const listeners = new Set()
export function onStateChange(fn) { listeners.add(fn); return () => listeners.delete(fn) }
function emit() {
    for (const fn of listeners) {
        try { fn(snapshot()) } catch { /* ignore listener errors */ }
    }
}

export function snapshot() {
    const dest = (statusCache && statusCache.destination) || 'off'
    return {
        available: available && dest !== 'off',
        destination: dest,
        ready: !!(statusCache && statusCache.ready),
        model: (statusCache && statusCache.model) || '',
        modelDownloaded: !!(statusCache && statusCache.model_downloaded),
        recording: !!(active && !active.stopping),
        opening: !!(active && active.opening && !active.stopping),
        stopping: !!(active && active.stopping),
        preparing,
        targetId: active ? active.target.id : null,
        partial: active ? active.partial : '',
        level: active ? active.level : 0,
        elapsedMs: active ? Math.max(0, Date.now() - active.startedAt) : 0,
        shortcutMode: (statusCache && statusCache.settings && statusCache.settings.shortcut_mode) || 'auto',
    }
}

export function isRecording(targetId = null) {
    if (!active) return false
    return targetId ? active.target.id === targetId : true
}

export async function refreshStatus() {
    const data = await get('/api/voice/status')
    if (!data) {
        const why = failed.get('/api/voice/status')
        if (why && why.code === 'no-route') available = false
        statusCache = null
        emit()
        return null
    }
    available = true
    statusCache = data
    emit()
    return data
}

export function warmUp() {
    if (!available || !statusCache || statusCache.destination !== 'local') return
    if (!statusCache.model_downloaded || !statusCache.engine || !statusCache.engine.installed) return
    if (active || preparing) return
    const now = Date.now()
    if (now - lastWarmAt < WARM_COOLDOWN_MS) return
    lastWarmAt = now
    post('/api/voice/prepare', { warm: true, download: false }).catch(() => {})
}

// Single-step first-download confirmation dialog (AGENTS.md: name, size, action, no prose).
async function confirmFirstDownload(st) {
    const modelsRes = await get('/api/voice/models')
    const list = (modelsRes && Array.isArray(modelsRes.models)) ? modelsRes.models : []
    const entry = list.find((m) => m.id === st.model)
    const label = entry ? (tt(entry.title_zh, entry.title_en) || entry.name) : st.model
    const sizeText = entry && entry.size ? fmtSize(entry.size) : ''

    return new Promise((resolve) => {
        const d = dialog(
            `<div class="dlg-head"><h3>${esc(tt('下载语音模型', 'Download voice model'))}</h3></div>`
            + `<div class="dlg-body">`
            + `<p class="say"><b>${esc(label)}</b>${sizeText ? ` · ${esc(sizeText)}` : ''}</p>`
            + `<div class="dlg-status" data-voice-dl-status></div>`
            + `</div>`
            + `<div class="dlg-foot">`
            + `<button type="button" class="b" data-voice-dl-cancel>${esc(tt('取消', 'Cancel'))}</button>`
            + `<button type="button" class="b pri" data-voice-dl-go>${esc(tt('下载并启用', 'Download'))}</button>`
            + `</div>`,
            { onClose: () => resolve(false) }
        )
        const statusEl = d.querySelector('[data-voice-dl-status]')
        const cancelBtn = d.querySelector('[data-voice-dl-cancel]')
        const goBtn = d.querySelector('[data-voice-dl-go]')
        cancelBtn.onclick = () => { closeDialog(); resolve(false) }
        goBtn.onclick = async () => {
            goBtn.disabled = true
            cancelBtn.disabled = true
            preparing = true
            emit()
            statusEl.innerHTML = `<span class="spin"></span> ${esc(tt('正在下载…', 'Downloading…'))}`
            const r = await post('/api/voice/prepare', { model: st.model, warm: true, download: true })
            preparing = false
            if (!r.ok) {
                goBtn.disabled = false
                cancelBtn.disabled = false
                statusEl.innerHTML = `<span class="c-failed">✕ ${esc(r.error || tt('下载失败', 'Download failed'))}</span>`
                emit()
                return
            }
            await refreshStatus()
            closeDialog()
            resolve(true)
        }
    })
}

function stopCapture(session) {
    if (!session) return
    clearTimeout(session.maxTimer)
    clearInterval(session.tickTimer)
    session.maxTimer = null
    session.tickTimer = null
    try { if (session.workletNode) { session.workletNode.port.onmessage = null; session.workletNode.disconnect() } } catch {}
    try { if (session.scriptNode) { session.scriptNode.onaudioprocess = null; session.scriptNode.disconnect() } } catch {}
    try { if (session.gainNode) session.gainNode.disconnect() } catch {}
    try { if (session.sourceNode) session.sourceNode.disconnect() } catch {}
    try { if (session.audioCtx && session.audioCtx.state !== 'closed') session.audioCtx.close() } catch {}
    try {
        if (session.mediaStream) {
            for (const track of session.mediaStream.getTracks()) track.stop()
        }
    } catch {}
    session.workletNode = null
    session.scriptNode = null
    session.gainNode = null
    session.sourceNode = null
    session.audioCtx = null
    session.mediaStream = null
}

function stopMedia(session) {
    if (!session) return
    stopCapture(session)
    session.pcmChunks = []
    session.feedQueue = []
}

function pumpFeeds(session) {
    if (session.pumpPromise || session.canceled || session.destination !== 'local' || !session.streamId) {
        return session.pumpPromise || Promise.resolve()
    }
    const run = (async () => {
        try {
            while (session.feedQueue.length && !session.canceled) {
                const chunk = session.feedQueue.shift()
                const r = await post('/api/voice/stream', {
                    action: 'feed',
                    stream_id: session.streamId,
                    sample_rate: TARGET_SAMPLE_RATE,
                    pcm_f32_b64: encodeFloat32Base64(chunk),
                })
                if (session.canceled) return
                if (r.ok && r.data && typeof r.data.partial === 'string') {
                    session.partial = r.data.partial
                    emit()
                }
            }
        } finally {
            session.pumpPromise = null
            if (session.feedQueue.length && !session.canceled && session.streamId) {
                pumpFeeds(session)
            }
        }
    })()
    session.pumpPromise = run
    return run
}

async function waitForFeedDrain(session) {
    const deadline = Date.now() + 60_000
    while (!session.canceled && Date.now() < deadline) {
        if (!session.pumpPromise && !session.feedQueue.length) return
        const p = session.pumpPromise || pumpFeeds(session)
        await Promise.race([
            p,
            new Promise((r) => setTimeout(r, Math.max(0, deadline - Date.now()))),
        ])
    }
}

export async function start(app, target) {
    if (active) return false
    const st = statusCache || await refreshStatus()
    if (!st || !available || st.destination === 'off') {
        toast(tt('语音输入未启用', 'Voice input unavailable'), { error: true })
        return false
    }
    if (st.destination === 'local' && (!st.model_downloaded || !(st.engine && st.engine.installed))) {
        const ok = await confirmFirstDownload(st)
        if (!ok) return false
    }
    if (st.destination === 'cloud' && !(st.cloud && st.cloud.configured)) {
        toast(tt('请先设置 HARNESS_STT_API_KEY 或 OPENAI_API_KEY', 'Set HARNESS_STT_API_KEY or OPENAI_API_KEY'), { error: true })
        return false
    }
    if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== 'function') {
        toast(tt('当前环境不支持麦克风采集', 'Microphone capture unavailable'), { error: true })
        return false
    }

    let mediaStream
    try {
        mediaStream = await navigator.mediaDevices.getUserMedia({
            audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
        })
    } catch (e) {
        const name = e && e.name
        const msg = name === 'NotAllowedError'
            ? tt('麦克风权限被拒绝', 'Microphone permission denied')
            : name === 'NotFoundError'
                ? tt('未检测到麦克风设备', 'No microphone found')
                : tt('无法打开麦克风', 'Could not open microphone')
        toast(msg, { error: true })
        return false
    }

    if (active) {
        try { for (const track of mediaStream.getTracks()) track.stop() } catch {}
        return false
    }

    const session = {
        target,
        app,
        destination: st.destination,
        streamId: null,
        opening: st.destination === 'local',
        openPromise: null,
        startedAt: Date.now(),
        level: 0,
        partial: '',
        audioCtx: null,
        mediaStream,
        sourceNode: null,
        workletNode: null,
        scriptNode: null,
        gainNode: null,
        pcmChunks: [],
        feedQueue: [],
        pumpPromise: null,
        maxTimer: null,
        tickTimer: null,
        stopping: false,
        canceled: false,
    }
    active = session
    emit()

    // Start local audio buffering immediately so spoken words during cold stream open are never clipped.
    const AudioCtx = window.AudioContext || window.webkitAudioContext
    const ctx = new AudioCtx()
    session.audioCtx = ctx
    const source = ctx.createMediaStreamSource(mediaStream)
    session.sourceNode = source
    // Route capture through a zero-gain sink to guarantee zero microphone loopback in WebKit/WKWebView.
    const silentSink = ctx.createGain()
    silentSink.gain.value = 0
    silentSink.connect(ctx.destination)
    session.gainNode = silentSink

    const onChunk = (f32, rms) => {
        if (session.canceled || session.stopping) return
        session.level = Math.max(0, Math.min(1, rms * 4.5))
        if (session.destination === 'local') {
            session.feedQueue.push(f32)
            if (session.streamId) pumpFeeds(session)
        } else {
            session.pcmChunks.push(f32)
        }
        emit()
    }

    let usedWorklet = false
    if (ctx.audioWorklet && typeof ctx.audioWorklet.addModule === 'function') {
        try {
            await ctx.audioWorklet.addModule(WORKLET_URL)
            if (session.canceled || session.stopping || active !== session) {
                if (session.canceled) stopMedia(session)
                return false
            }
            const node = new AudioWorkletNode(ctx, 'harness-voice-capture')
            node.port.onmessage = (ev) => {
                if (!ev.data || !ev.data.pcm) return
                onChunk(new Float32Array(ev.data.pcm), ev.data.rms || 0)
            }
            source.connect(node)
            node.connect(silentSink)
            session.workletNode = node
            usedWorklet = true
        } catch {
            usedWorklet = false
        }
    }
    if (session.canceled || session.stopping || active !== session) {
        if (session.canceled) stopMedia(session)
        return false
    }
    if (!usedWorklet && typeof ctx.createScriptProcessor === 'function') {
        const node = ctx.createScriptProcessor(4096, 1, 1)
        node.onaudioprocess = (ev) => {
            const raw = ev.inputBuffer.getChannelData(0)
            const resampled = downsampleFloat32(raw, ctx.sampleRate, TARGET_SAMPLE_RATE)
            onChunk(resampled, computeRmsLevel(resampled) / 4.5)
        }
        source.connect(node)
        node.connect(silentSink)
        session.scriptNode = node
    }

    session.tickTimer = setInterval(() => emit(), 250)
    session.maxTimer = setTimeout(() => {
        if (active === session && !session.stopping) {
            toast(tt('已达到 5 分钟录音上限', '5-minute recording limit reached'))
            stop({ andSend: false })
        }
    }, MAX_RECORDING_MS)

    const publicContext = collectPublicContext(app)
    if (session.destination === 'local') {
        const openTask = (async () => {
            const opened = await post('/api/voice/stream', { action: 'open', public_context: publicContext })
            session.opening = false
            if (session.canceled || active !== session) {
                if (opened.ok && opened.data && opened.data.stream_id) {
                    post('/api/voice/stream', { action: 'discard', stream_id: opened.data.stream_id }).catch(() => {})
                }
                stopMedia(session)
                return false
            }
            if (!opened.ok) {
                stopMedia(session)
                if (active === session) active = null
                emit()
                said(opened)
                return false
            }
            session.streamId = opened.data.stream_id
            if (session.feedQueue.length) pumpFeeds(session)
            emit()
            return true
        })()
        session.openPromise = openTask
        const ok = await openTask
        if (session.openPromise === openTask) session.openPromise = null
        return ok
    }

    emit()
    return true
}

export async function stop({ andSend = false } = {}) {
    const session = active
    if (!session || session.stopping) return ''
    session.stopping = true
    stopCapture(session)
    emit()

    let finalText = ''
    try {
        if (session.openPromise) {
            await session.openPromise
        }
        if (session.canceled) return ''
        if (session.destination === 'local' && session.streamId) {
            await waitForFeedDrain(session)
            if (session.canceled) return ''
            const res = await post('/api/voice/stream', { action: 'stop', stream_id: session.streamId })
            if (res.ok && res.data) finalText = String(res.data.text || '').trim()
            else if (!session.canceled) said(res)
        } else if (session.destination === 'cloud') {
            const total = session.pcmChunks.reduce((n, c) => n + c.length, 0)
            const joined = new Float32Array(total)
            let off = 0
            for (const c of session.pcmChunks) { joined.set(c, off); off += c.length }
            if (total > 0) {
                const res = await post('/api/voice/transcribe', {
                    destination: 'cloud',
                    sample_rate: TARGET_SAMPLE_RATE,
                    pcm_f32_b64: encodeFloat32Base64(joined),
                    public_context: collectPublicContext(session.app),
                })
                if (res.ok && res.data) finalText = String(res.data.text || '').trim()
                else if (!session.canceled) said(res)
            }
        }
    } finally {
        stopMedia(session)
        if (active === session) active = null
        emit()
    }

    if (finalText && session.target && typeof session.target.onInsert === 'function') {
        session.target.onInsert(finalText)
    }
    if (andSend && session.target && typeof session.target.onSend === 'function') {
        session.target.onSend()
    }
    return finalText
}

export function cancel() {
    const session = active
    if (!session) return false
    session.canceled = true
    const streamId = session.streamId
    const dest = session.destination
    stopMedia(session)
    active = null
    emit()
    if (dest === 'local' && streamId) {
        post('/api/voice/stream', { action: 'discard', stream_id: streamId }).catch(() => {})
    }
    return true
}

export function cancelIfActive() {
    if (!active) return false
    return cancel()
}

export async function toggle(app, target) {
    if (active) {
        if (active.target.id === target.id) return stop({ andSend: false })
        cancel()
    }
    return start(app, target)
}

export function renderVoiceBarHtml(st, targetId) {
    const mine = (st.recording || st.stopping) && st.targetId === targetId
    if (!mine) return ''
    const lvl = st.level || 0
    const heights = [0.45, 0.8, 1.0, 0.72, 0.5].map((w) => Math.max(20, Math.round(20 + lvl * w * 80)))
    const bars = heights.map((h) => `<i style="height:${h}%"></i>`).join('')
    const status = st.stopping
        ? `<span class="voice-partial">${esc(tt('正在转录…', 'Transcribing…'))}</span>`
        : st.opening
            ? `<span class="voice-partial">${esc(tt('正在准备…', 'Preparing…'))}</span>`
            : `<span class="voice-partial">${esc(st.partial || tt('正在聆听…', 'Listening…'))}</span>`
    return `<span class="voice-dot" aria-hidden="true"></span>`
        + `<span class="voice-wave" aria-hidden="true">${bars}</span>`
        + status
        + `<span class="voice-time">${esc(formatElapsed(st.elapsedMs))}</span>`
        + `<button type="button" class="voice-cancel" data-act="voice-cancel" aria-label="${esc(tt('取消听写', 'Cancel dictation'))}" data-tip="${esc(tt('取消', 'Cancel'))}" data-keys="Esc">${icon('close', 12)}</button>`
}
