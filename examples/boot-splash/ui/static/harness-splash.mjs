// Minimal built-in desktop reference splash for `examples/boot-splash`.
// Implements the standard 2-method boot-splash adapter contract: `mount(ctx)` / `unmount()`.
// Zero top-level DOM side effects so Node headless tests can import cleanly.

let rootEl = null
let doneTimer = null
let fadeTimer = null
let keyHandler = null
let audioCtx = null

function esc(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
}

function playSoftChime() {
    const AudioCtor = typeof AudioContext !== 'undefined'
        ? AudioContext
        : (typeof webkitAudioContext !== 'undefined' ? webkitAudioContext : null)
    if (!AudioCtor) return
    try {
        audioCtx = new AudioCtor()
        const now = audioCtx.currentTime
        const notes = [440, 659.25]
        notes.forEach((freq, idx) => {
            const osc = audioCtx.createOscillator()
            const gain = audioCtx.createGain()
            osc.type = 'sine'
            osc.frequency.setValueAtTime(freq, now + idx * 0.14)
            gain.gain.setValueAtTime(0.0001, now + idx * 0.14)
            gain.gain.exponentialRampToValueAtTime(0.035, now + idx * 0.14 + 0.03)
            gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.14 + 0.34)
            osc.connect(gain)
            gain.connect(audioCtx.destination)
            osc.start(now + idx * 0.14)
            osc.stop(now + idx * 0.14 + 0.36)
        })
    } catch { /* ignore autoplay or unavailable audio */ }
}

function cleanupDom() {
    if (doneTimer) { clearTimeout(doneTimer); doneTimer = null }
    if (fadeTimer) { clearTimeout(fadeTimer); fadeTimer = null }
    if (keyHandler && typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
        window.removeEventListener('keydown', keyHandler)
        keyHandler = null
    }
    if (audioCtx) {
        try { audioCtx.close() } catch { /* ignore */ }
        audioCtx = null
    }
    if (rootEl && rootEl.parentNode) {
        rootEl.parentNode.removeChild(rootEl)
    }
    rootEl = null
}

export function unmount() {
    cleanupDom()
}

export async function mount(ctx = {}) {
    cleanupDom()
    const container = (typeof ctx.overlayHost === 'function' ? ctx.overlayHost() : ctx.overlayHost)
        || (typeof document !== 'undefined' ? document.body : null)
    if (typeof document === 'undefined' || !container) {
        if (typeof ctx.onDone === 'function') ctx.onDone()
        return
    }

    const theme = ctx.theme === 'light' ? 'light' : 'dark'
    const lang = ctx.lang === 'zh' ? 'zh' : 'en'
    const identity = ctx.identity || {}
    const identityName = identity.name || 'Ghost'
    const identityId = identity.id || 'HRN0001'

    let finished = false
    const finish = () => {
        if (finished) return
        finished = true
        cleanupDom()
        if (typeof ctx.isStale === 'function' && ctx.isStale()) return
        if (typeof ctx.onDone === 'function') ctx.onDone()
    }

    const el = document.createElement('div')
    el.id = 'hb-harness-splash'
    el.setAttribute('role', 'dialog')
    el.setAttribute('aria-label', lang === 'zh' ? '开机动画' : 'Boot splash')
    el.dataset.hbBootOverlay = '1'
    el.dataset.modalOverlay = '1'
    el.dataset.theme = theme
    el.innerHTML = `<div class="hs-card">`
        + `<div class="hs-tag">BOOT // L4-BOUNDARY-OK</div>`
        + `<h1 class="hs-title">THE HARNESS</h1>`
        + `<div class="hs-track"><div class="hs-fill"></div></div>`
        + `<div class="hs-identity">${esc(identityName)} · ${esc(identityId)}</div>`
        + `<div class="hs-hint">${lang === 'zh' ? '点击或按空格跳过' : 'Click or press Space to skip'}</div>`
        + `</div>`

    el.addEventListener('click', () => finish())
    keyHandler = (ev) => {
        if (ev && (ev.key === ' ' || ev.key === 'Enter' || ev.key === 'Escape')) {
            finish()
        }
    }
    if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
        window.addEventListener('keydown', keyHandler)
    }

    rootEl = el
    container.appendChild(el)

    if (ctx.sound) playSoftChime()

    fadeTimer = setTimeout(() => {
        if (!finished && rootEl && rootEl.classList) rootEl.classList.add('is-leaving')
    }, 2200)
    doneTimer = setTimeout(() => finish(), 2500)
}
