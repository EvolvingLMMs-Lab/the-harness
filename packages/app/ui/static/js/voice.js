// Desktop voice input (ChatGPT Desktop / Doubao Desktop style):
// Click mic or press Option+Space to toggle an inline live-waveform dictation bar inside the composer;
// click ✓ (or press Option+Space) to transcribe locally via POST /api/app/voice {action:"transcribe"}
// and insert the text directly into the composer textarea for review/editing, or ✕ / Esc to cancel.
import { tt } from './i18n.js'
import { sessionKey } from './api.js'
import { $, toast } from './ui.js'
import { icon } from './icons.js'

const WAVE_BAR_COUNT = 28

function authHeaders(json = true) {
    const tok = sessionKey()
    return {
        ...(json ? { 'Content-Type': 'application/json' } : {}),
        ...(tok ? { 'X-Session-API-Key': tok } : {}),
    }
}

const recState = {
    recording: false,
    transcribing: false,
    stream: null,
    recorder: null,
    audioCtx: null,
    analyser: null,
    rafId: 0,
    startedAt: 0,
    chunks: [],
    mime: 'audio/webm',
    onTranscript: null,
}

const listeners = new Set()
export function onVoiceState(fn) { listeners.add(fn); return () => listeners.delete(fn) }
function emitState() {
    const st = getState()
    for (const fn of listeners) {
        try { fn(st) } catch { /* ignore */ }
    }
}

export function isRecording() { return recState.recording }
export function isTranscribing() { return recState.transcribing }

export function getState() {
    return {
        recording: recState.recording,
        transcribing: recState.transcribing,
    }
}

let warmed = false
export function warmUp() {
    if (warmed || typeof fetch !== 'function') return
    warmed = true
    fetch('/api/app/voice', { method: 'GET', headers: authHeaders(false) }).catch(() => {})
}

function stopMeter() {
    if (recState.rafId && typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(recState.rafId)
    }
    recState.rafId = 0
    if (recState.audioCtx) {
        try { recState.audioCtx.close() } catch { /* ignore */ }
        recState.audioCtx = null
    }
    recState.analyser = null
}

export function formatRecTime(ms) {
    const totalSec = Math.max(0, Math.floor(ms / 1000))
    const m = Math.floor(totalSec / 60)
    const s = totalSec % 60
    return `${m}:${String(s).padStart(2, '0')}`
}

function startMeter(stream) {
    stopMeter()
    const AudioCtx = typeof window !== 'undefined' && (window.AudioContext || window.webkitAudioContext)
    if (AudioCtx && stream) {
        try {
            const ctx = new AudioCtx()
            const src = ctx.createMediaStreamSource(stream)
            const analyser = ctx.createAnalyser()
            analyser.fftSize = 64
            src.connect(analyser)
            recState.audioCtx = ctx
            recState.analyser = analyser
        } catch { /* fallback to synthetic pulse */ }
    }
    const bins = recState.analyser ? new Uint8Array(recState.analyser.frequencyBinCount) : null
    const tick = () => {
        if (!recState.recording) return
        const bar = $('.pg-voice-bar')
        if (bar) {
            const timerEl = bar.querySelector('.vb-time')
            if (timerEl) timerEl.textContent = formatRecTime(Date.now() - recState.startedAt)
            const bars = bar.querySelectorAll('.vb-wave span')
            if (bins && recState.analyser) {
                recState.analyser.getByteFrequencyData(bins)
                for (let i = 0; i < bars.length; i++) {
                    const v = bins[i % bins.length] / 255
                    const h = Math.max(4, Math.round(4 + v * 20))
                    bars[i].style.height = `${h}px`
                }
            } else {
                const t = Date.now() / 160
                for (let i = 0; i < bars.length; i++) {
                    const v = 0.25 + 0.55 * Math.abs(Math.sin(t + i * 0.45))
                    bars[i].style.height = `${Math.max(4, Math.round(4 + v * 16))}px`
                }
            }
        }
        if (typeof requestAnimationFrame === 'function') {
            recState.rafId = requestAnimationFrame(tick)
        }
    }
    if (typeof requestAnimationFrame === 'function') {
        recState.rafId = requestAnimationFrame(tick)
    }
}

export function voiceBarHtml() {
    const spans = Array.from({ length: WAVE_BAR_COUNT }, () => '<span></span>').join('')
    return `<div class="pg-voice-bar" hidden>`
        + `<span class="vb-dot" aria-hidden="true"></span>`
        + `<span class="vb-status">${tt('正在聆听…', 'Listening…')}</span>`
        + `<div class="vb-wave" aria-hidden="true">${spans}</div>`
        + `<span class="vb-time">0:00</span>`
        + `<button type="button" class="vb-btn vb-cancel" data-act="voice-cancel" aria-label="${tt('取消录音', 'Cancel recording')}" data-tip="${tt('取消 (Esc)', 'Cancel (Esc)')}">${icon('close', 14)}</button>`
        + `<button type="button" class="vb-btn vb-done" data-act="voice-done" aria-label="${tt('转写到输入框', 'Transcribe to composer')}" data-tip="${tt('转写到输入框', 'Insert into composer')}">${icon('check', 14)}</button>`
        + `<button type="button" class="vb-btn vb-send" data-act="voice-send" aria-label="${tt('转写并直接发送', 'Transcribe and send')}" data-tip="${tt('转写并发送 (Enter)', 'Transcribe & send (Enter)')}">${icon('send', 14)}</button>`
        + `</div>`
}

function blobToBase64(blob) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader()
        reader.onloadend = () => {
            const res = String(reader.result || '')
            const idx = res.indexOf(',')
            resolve(idx >= 0 ? res.slice(idx + 1) : res)
        }
        reader.onerror = () => reject(reader.error || new Error('read failed'))
        reader.readAsDataURL(blob)
    })
}

function detectLanguageHint() {
    const lang = (typeof document !== 'undefined' && document.documentElement && document.documentElement.lang) || ''
    if (lang.toLowerCase().startsWith('zh')) return 'zh'
    return ''
}

export async function transcribeBlob(blob, mime = '') {
    recState.transcribing = true
    emitState()
    try {
        const b64 = await blobToBase64(blob)
        const language = detectLanguageHint()
        const res = await fetch('/api/app/voice', {
            method: 'POST',
            headers: authHeaders(true),
            body: JSON.stringify({
                action: 'transcribe',
                audio_base64: b64,
                mime: mime || blob.type || 'audio/webm',
                ...(language ? { language } : {}),
            }),
        })
        const data = await res.json().catch(() => null)
        if (!res.ok || !data || !data.ok) {
            throw new Error((data && data.error) || `HTTP ${res.status}`)
        }
        return String(data.text || '').trim()
    } finally {
        recState.transcribing = false
        emitState()
    }
}

export async function startRecording(onTranscript) {
    if (recState.recording || recState.transcribing) return false
    if (typeof navigator === 'undefined' || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        toast(tt('当前环境不支持麦克风录音', 'Microphone recording is not available in this browser'))
        return false
    }
    try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
        const mime = (typeof MediaRecorder !== 'undefined' && MediaRecorder.isTypeSupported('audio/webm;codecs=opus'))
            ? 'audio/webm;codecs=opus'
            : (typeof MediaRecorder !== 'undefined' && MediaRecorder.isTypeSupported('audio/webm') ? 'audio/webm' : '')
        const recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream)
        recState.stream = stream
        recState.recorder = recorder
        recState.chunks = []
        recState.mime = mime || recorder.mimeType || 'audio/webm'
        recState.onTranscript = onTranscript
        recState.recording = true
        recState.startedAt = Date.now()
        recorder.ondataavailable = (ev) => {
            if (ev.data && ev.data.size > 0) recState.chunks.push(ev.data)
        }
        recorder.start(100)
        startMeter(stream)
        emitState()
        return true
    } catch (err) {
        toast(tt(`无法打开麦克风：${err.message || err}`, `Microphone error: ${err.message || err}`))
        return false
    }
}

export async function stopRecording({ cancel = false, onTranscript: overrideCallback = null } = {}) {
    if (!recState.recording || !recState.recorder) return null
    const recorder = recState.recorder
    const stream = recState.stream
    const mime = recState.mime
    const onTranscript = typeof overrideCallback === 'function' ? overrideCallback : recState.onTranscript
    recState.recording = false
    recState.recorder = null
    recState.stream = null
    stopMeter()
    emitState()

    const blob = await new Promise((resolve) => {
        recorder.onstop = () => {
            const out = new Blob(recState.chunks, { type: mime || 'audio/webm' })
            recState.chunks = []
            resolve(out)
        }
        try { recorder.stop() } catch { resolve(null) }
    })
    if (stream) {
        for (const t of stream.getTracks()) { try { t.stop() } catch { /* ignore */ } }
    }
    if (cancel || !blob || blob.size < 200) return null
    try {
        const text = await transcribeBlob(blob, mime)
        if (text && typeof onTranscript === 'function') {
            await onTranscript(text)
        }
        return text
    } catch (err) {
        toast(tt(`语音转写失败：${err.message || err}`, `Transcription failed: ${err.message || err}`))
        return null
    }
}

export function syncComposerButtons() {
    const compose = $('.pg-compose')
    const bar = $('.pg-voice-bar')
    const micBtn = $('.pg-tools .voice-mic')
    const activeDictation = recState.recording || recState.transcribing
    if (compose) {
        compose.classList.toggle('is-dictating', activeDictation)
    }
    if (bar) {
        bar.hidden = !activeDictation
        bar.classList.toggle('is-transcribing', recState.transcribing)
        const st = bar.querySelector('.vb-status')
        if (st) st.textContent = recState.transcribing ? tt('本地转写中…', 'Transcribing…') : tt('正在聆听…', 'Listening…')
        const doneBtn = bar.querySelector('.vb-done')
        if (doneBtn) doneBtn.disabled = recState.transcribing
        const sendBtn = bar.querySelector('.vb-send')
        if (sendBtn) sendBtn.disabled = recState.transcribing
    }
    if (micBtn) {
        micBtn.classList.toggle('is-recording', recState.recording)
        micBtn.classList.toggle('is-transcribing', recState.transcribing)
        micBtn.setAttribute('aria-pressed', recState.recording ? 'true' : 'false')
        const micTip = recState.recording
            ? tt('点击完成并转写', 'Click to finish & transcribe')
            : tt('语音输入（点击开始/结束）', 'Voice dictation (click or ⌥Space)')
        micBtn.setAttribute('data-tip', micTip)
        micBtn.setAttribute('aria-label', micTip)
    }
}

if (typeof window !== 'undefined') {
    window.__harnessVoice = {
        getState,
        transcribeBlob,
        syncComposerButtons,
    }
}
