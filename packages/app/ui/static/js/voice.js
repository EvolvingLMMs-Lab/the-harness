// Desktop voice module:
//   1. Push-to-Talk (hold mic button or hold Option+Space) -> record -> POST /api/app/voice {action:"transcribe"} -> auto-send.
//   2. Sentence-level streaming TTS: watches Ghost Bot's live reply text, splits on sentence boundaries as tokens arrive,
//      pre-fetches MP3 via POST /api/app/voice {action:"speak"} and plays sentence #1 immediately while sentence #2 synthesizes.
//   3. Instant Barge-in: typing in composer, pressing Esc, or starting push-to-talk immediately stops audio and aborts pending fetches.
import { tt } from './i18n.js'
import { sessionKey } from './api.js'
import { $, toast } from './ui.js'
import { icon } from './icons.js'

const TTS_PREF_KEY = 'harness.voice.tts_enabled'

function authHeaders(json = true) {
    const tok = sessionKey()
    return {
        ...(json ? { 'Content-Type': 'application/json' } : {}),
        ...(tok ? { 'X-Session-API-Key': tok } : {}),
    }
}

// ── Markdown-aware incremental sentence splitter ──
// Returns { sentences: string[], remainder: string }
// When `fastFirst` is true, also splits the very first chunk on a clause boundary (， / , / ；)
// once >= 12 visible chars so time-to-first-audio stays sub-second even on long first sentences.
export function splitSpeakableSentences(rawBuffer, { flush = false, fastFirst = false } = {}) {
    const buf = String(rawBuffer || '')
    if (!buf.trim()) return { sentences: [], remainder: flush ? '' : buf }

    // If we are inside an unclosed fenced code block, wait until it closes (unless flushing).
    const fenceMatches = buf.match(/```/g)
    if (!flush && fenceMatches && fenceMatches.length % 2 === 1) {
        return { sentences: [], remainder: buf }
    }

    const sentences = []
    let cursor = 0
    if (fastFirst) {
        const clauseRe = /([。！？!?]+|[，、；：]|,\s+|;\s+|\.\s+|\n{2,}|\n(?=[-#*\d]))/g
        let cm
        while ((cm = clauseRe.exec(buf)) !== null) {
            const end = cm.index + cm[0].length
            const seg = buf.slice(0, end)
            const visible = seg.replace(/```[\s\S]*?```/g, '').replace(/[*_`#>]/g, '').trim()
            const isSentenceEnd = /[。！？!?]/.test(cm[0])
            if ((isSentenceEnd && visible.length > 0) || visible.length >= 6) {
                if (visible.length > 0) sentences.push(seg.trim())
                cursor = end
                break
            }
        }
    }

    // Clause & sentence boundaries: split on terminal punctuation or long clauses (>= 14 chars) so TTS stays locked to text streaming
    const boundaryRe = /([。！？!?]+|[，；]|,\s+|\.\s+|\n{2,}|\n(?=[-#*\d]))/g
    boundaryRe.lastIndex = cursor
    let m
    while ((m = boundaryRe.exec(buf)) !== null) {
        const end = m.index + m[0].length
        const seg = buf.slice(cursor, end)
        const visible = seg.replace(/```[\s\S]*?```/g, '').replace(/[*_`#>]/g, '').trim()
        const isTerminal = /[。！？!?]/.test(m[0]) || /^\.\s+$/.test(m[0]) || /\n/.test(m[0])
        if ((isTerminal && (visible.length >= 4 || /[。！？!?]/.test(m[0]))) || (!isTerminal && visible.length >= 14)) {
            if (visible.length > 0) sentences.push(seg.trim())
            cursor = end
        }
    }

    let remainder = buf.slice(cursor)
    if (flush) {
        const tail = remainder.trim()
        if (tail) sentences.push(tail)
        remainder = ''
    }
    return { sentences, remainder }
}

// ── Streaming TTS queue with instant Barge-in ──
// Opt-in by default on desktop (like ChatGPT Desktop / Doubao Desktop): user chooses whether to enable read-aloud.
let ttsEnabled = false
try {
    const saved = localStorage.getItem(TTS_PREF_KEY)
    if (saved === '1') ttsEnabled = true
} catch { /* ignore */ }

let generation = 0
let queue = [] // [{ id, text, controller, audioPromise }]
let playing = false
let currentAudio = null
let currentUrl = null

// Stream tracking for the currently active assistant reply
let streamState = {
    chatKey: '',
    spokenOffset: 0,
    lastFullText: '',
    lastFinalSeq: 0,
    bargeInBlocked: false,
    firstChunkSent: false,
}

const listeners = new Set()
export function onVoiceState(fn) { listeners.add(fn); return () => listeners.delete(fn) }
function emitState() {
    const st = getState()
    for (const fn of listeners) {
        try { fn(st) } catch { /* ignore */ }
    }
}

export function isTtsEnabled() { return ttsEnabled }
export function isSpeaking() { return playing || queue.length > 0 }
export function isRecording() { return recState.recording }
export function isTranscribing() { return recState.transcribing }

export function getState() {
    return {
        ttsEnabled,
        speaking: isSpeaking(),
        recording: recState.recording,
        transcribing: recState.transcribing,
        queueLength: queue.length,
        generation,
    }
}

let warmed = false
export function warmUp() {
    if (warmed || typeof fetch !== 'function') return
    warmed = true
    fetch('/api/app/voice', { method: 'GET', headers: authHeaders(false) }).catch(() => {})
}

export function setTtsEnabled(on) {
    ttsEnabled = Boolean(on)
    try { localStorage.setItem(TTS_PREF_KEY, ttsEnabled ? '1' : '0') } catch { /* ignore */ }
    if (!ttsEnabled) bargeIn('tts-muted')
    emitState()
}

export function toggleTts() {
    setTtsEnabled(!ttsEnabled)
    toast(ttsEnabled
        ? tt('语音对话已开启（流式朗读）', 'Voice mode ON (streaming read-aloud)')
        : tt('语音对话已关闭（静音）', 'Voice mode OFF (silent)'))
    return ttsEnabled
}

export function bargeIn(reason = 'user') {
    const hadActivity = playing || queue.length > 0 || currentAudio !== null
    generation += 1
    for (const item of queue) {
        try { item.controller.abort() } catch { /* ignore */ }
    }
    queue = []
    if (currentAudio) {
        try {
            currentAudio.pause()
            currentAudio.currentTime = 0
            currentAudio.src = ''
        } catch { /* ignore */ }
        currentAudio = null
    }
    if (currentUrl) {
        try { URL.revokeObjectURL(currentUrl) } catch { /* ignore */ }
        currentUrl = null
    }
    playing = false
    if (reason === 'typing' || reason === 'ptt' || reason === 'stop') {
        streamState.bargeInBlocked = true
    }
    if (hadActivity) emitState()
    return hadActivity
}

async function fetchSentenceAudio(text, controller) {
    const res = await fetch('/api/app/voice', {
        method: 'POST',
        headers: authHeaders(true),
        body: JSON.stringify({ action: 'speak', text }),
        signal: controller.signal,
    })
    if (!res.ok) return null
    const ct = (res.headers.get('content-type') || '').toLowerCase()
    if (!ct.includes('audio/')) return null
    return await res.blob()
}

function enqueueSentence(sentence) {
    const text = String(sentence || '').trim()
    if (!text || !ttsEnabled) return
    const myGen = generation
    const controller = new AbortController()
    const audioPromise = fetchSentenceAudio(text, controller).catch(() => null)
    queue.push({ text, controller, audioPromise, gen: myGen })
    emitState()
    if (!playing) drainQueue(myGen)
}

async function drainQueue(expectedGen) {
    if (playing) return
    playing = true
    emitState()
    try {
        while (queue.length > 0 && generation === expectedGen) {
            const item = queue.shift()
            if (!item || item.gen !== generation) break
            const blob = await item.audioPromise
            if (!blob || generation !== expectedGen) continue
            await playBlob(blob, expectedGen)
        }
    } finally {
        if (generation === expectedGen) {
            playing = false
            emitState()
        }
    }
}

function playBlob(blob, expectedGen) {
    return new Promise((resolve) => {
        if (generation !== expectedGen || typeof Audio !== 'function') { resolve(); return }
        const url = URL.createObjectURL(blob)
        currentUrl = url
        const audio = new Audio(url)
        currentAudio = audio
        let done = false
        const finish = () => {
            if (done) return
            done = true
            if (currentAudio === audio) currentAudio = null
            if (currentUrl === url) {
                try { URL.revokeObjectURL(url) } catch { /* ignore */ }
                currentUrl = null
            }
            resolve()
        }
        audio.onended = finish
        audio.onerror = finish
        const p = audio.play()
        if (p && typeof p.catch === 'function') {
            p.catch(() => finish())
        }
    })
}

// Called from app.js on every applyChatPayload (SSE stream tick or poll)
export function onChatPayload(chatKey, { live, unseen = [], initial = false, nowBusy = false } = {}) {
    if (initial) {
        const maxSeq = unseen.reduce((m, r) => (r && typeof r.seq === 'number' && r.seq > m ? r.seq : m), 0)
        streamState = { chatKey, spokenOffset: 0, lastFullText: '', lastFinalSeq: maxSeq, bargeInBlocked: false, firstChunkSent: false }
        return
    }
    if (streamState.chatKey !== chatKey) {
        bargeIn('chat-switch')
        streamState = { chatKey, spokenOffset: 0, lastFullText: '', lastFinalSeq: 0, bargeInBlocked: false, firstChunkSent: false }
    }
    if (!ttsEnabled) return

    // If a new user turn started, clear bargeInBlocked so the upcoming reply can be spoken
    for (const r of unseen) {
        if (r && r.event === 'user') {
            streamState.bargeInBlocked = false
            streamState.spokenOffset = 0
            streamState.lastFullText = ''
            streamState.firstChunkSent = false
        }
    }

    if (streamState.bargeInBlocked) return

    // 1. Live streaming reply text (grows token-by-token)
    const liveText = live && typeof live.text === 'string' ? live.text : ''
    if (liveText) {
        if (!liveText.startsWith(streamState.lastFullText)) {
            // New reply started
            streamState.spokenOffset = 0
            streamState.lastFullText = ''
            streamState.firstChunkSent = false
        }
        streamState.lastFullText = liveText
        const pending = liveText.slice(streamState.spokenOffset)
        const { sentences, remainder } = splitSpeakableSentences(pending, {
            flush: false,
            fastFirst: !streamState.firstChunkSent,
        })
        if (sentences.length > 0) {
            streamState.spokenOffset = liveText.length - remainder.length
            streamState.firstChunkSent = true
            for (const s of sentences) enqueueSentence(s)
        }
    }

    // 2. Final committed reply record(s) -> flush any remaining trailing sentence
    for (const r of unseen) {
        if (!r || r.event !== 'reply' || !r.text) continue
        if (typeof r.seq === 'number' && r.seq <= streamState.lastFinalSeq) continue
        if (typeof r.seq === 'number') streamState.lastFinalSeq = r.seq
        const finalText = String(r.text)
        const start = finalText.startsWith(streamState.lastFullText.slice(0, streamState.spokenOffset))
            ? streamState.spokenOffset
            : 0
        const tail = finalText.slice(start)
        const { sentences } = splitSpeakableSentences(tail, { flush: true })
        for (const s of sentences) enqueueSentence(s)
        streamState.spokenOffset = 0
        streamState.lastFullText = ''
    }

    // If turn stopped while live text had an unspoken tail without a reply record
    if (!nowBusy && !liveText && streamState.lastFullText && streamState.spokenOffset < streamState.lastFullText.length) {
        const tail = streamState.lastFullText.slice(streamState.spokenOffset)
        const { sentences } = splitSpeakableSentences(tail, { flush: true })
        for (const s of sentences) enqueueSentence(s)
        streamState.spokenOffset = 0
        streamState.lastFullText = ''
    }
}

// ── Desktop Dictation (ChatGPT Desktop / Doubao Desktop style) ──
// Click mic or press Option+Space to toggle inline live-waveform recording inside the composer;
// click ✓ (or press Option+Space / Enter) to transcribe locally into the textarea, or ✕ / Esc to cancel.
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

const WAVE_BAR_COUNT = 28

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

function formatRecTime(ms) {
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
        + `<button type="button" class="vb-btn vb-done" data-act="voice-done" aria-label="${tt('完成并转写', 'Finish and transcribe')}" data-tip="${tt('完成转写', 'Transcribe')}">${icon('check', 14)}</button>`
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

export async function transcribeBlob(blob, mime = '') {
    recState.transcribing = true
    emitState()
    try {
        const b64 = await blobToBase64(blob)
        const res = await fetch('/api/app/voice', {
            method: 'POST',
            headers: authHeaders(true),
            body: JSON.stringify({
                action: 'transcribe',
                audio_base64: b64,
                mime: mime || blob.type || 'audio/webm',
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
    // Barge-in immediately when user starts speaking!
    bargeIn('ptt')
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

export async function stopRecording({ cancel = false } = {}) {
    if (!recState.recording || !recState.recorder) return null
    const recorder = recState.recorder
    const stream = recState.stream
    const mime = recState.mime
    const onTranscript = recState.onTranscript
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

// Hands-free / mic-less demo helper: synthesize speech via backend, transcribe it through the exact same ASR path, and send!
export async function simulateVoiceUtterance(utteranceText, onTranscript) {
    bargeIn('ptt')
    const res = await fetch('/api/app/voice', {
        method: 'POST',
        headers: authHeaders(true),
        body: JSON.stringify({ action: 'simulate_speech', text: utteranceText }),
    })
    if (!res.ok) throw new Error(`simulate_speech failed: HTTP ${res.status}`)
    const audioBlob = await res.blob()
    const text = await transcribeBlob(audioBlob, 'audio/mpeg')
    if (text && typeof onTranscript === 'function') {
        await onTranscript(text)
    }
    return { audioBytes: audioBlob.size, text }
}

// Draw mic, TTS toggle, and inline dictation waveform bar states in composer
export function syncComposerButtons() {
    const compose = $('.pg-compose')
    const bar = $('.pg-voice-bar')
    const micBtn = $('.pg-tools .voice-mic')
    const ttsBtn = $('.pg-tools .voice-tts')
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
    if (ttsBtn) {
        ttsBtn.classList.toggle('is-on', ttsEnabled)
        ttsBtn.classList.toggle('is-off', !ttsEnabled)
        ttsBtn.classList.toggle('is-speaking', isSpeaking())
        ttsBtn.setAttribute('aria-pressed', ttsEnabled ? 'true' : 'false')
        ttsBtn.innerHTML = icon(ttsEnabled ? 'volume' : 'volumeOff')
        const tip = ttsEnabled
            ? tt('语音朗读：已开启（点击关闭）', 'Voice read-aloud: ON (click to mute)')
            : tt('语音朗读：已关闭（点击开启）', 'Voice read-aloud: OFF (click to enable)')
        ttsBtn.setAttribute('data-tip', tip)
        ttsBtn.setAttribute('aria-label', tip)
    }
}

if (typeof window !== 'undefined') {
    window.__harnessVoice = {
        getState,
        bargeIn,
        toggleTts,
        setTtsEnabled,
        transcribeBlob,
        simulateVoiceUtterance,
        splitSpeakableSentences,
    }
}
