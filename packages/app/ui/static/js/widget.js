// Sandboxed interactive HTML widget host (shared SSOT across inline chat feed & side panel).
//
// Security model (aligned with Claude Artifacts, Antigravity Generative UI, MCP Apps SEP-1865):
//   - Always renders inside <iframe sandbox="allow-scripts" srcdoc="..."> with NO allow-same-origin
//     (opaque null origin isolates host cookies, API tokens, localStorage, and DOM).
//   - Enforces a strict default-deny Content-Security-Policy inside srcdoc blocking external
//     scripts, fetches, frames, and stylesheets (100% self-contained & offline-safe).
//   - Authenticates every postMessage with both `event.source === iframe.contentWindow` and a
//     per-iframe random token; `send()` additionally requires real user activation + cooldown.
import { get, failed, sessionKey } from './api.js'
import { esc, tt, language } from './i18n.js'

export const WIDGET_SANDBOX = 'allow-scripts'
export const WIDGET_CSP = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; media-src data: blob:; font-src data:;"
export const MIN_INLINE_HEIGHT = 80
export const MAX_INLINE_HEIGHT = 640
export const DEFAULT_INLINE_HEIGHT = 180
export const MAX_BRIDGE_TEXT = 4000
export const SEND_COOLDOWN_MS = 1000
const CACHE_LIMIT = 32

const META_CSP_RE = /<meta\b[^>]*http-equiv\s*=\s*["']?content-security-policy["']?[^>]*>/gi
const DOCTYPE_RE = /^\s*<!doctype\b[^>]*>/i

const RAW_TEXT_TAGS = new Set(['script', 'style', 'textarea', 'title', 'xmp'])

function findRealOpenTag(html, tagName) {
    const target = tagName.toLowerCase()
    const len = html.length
    let i = 0
    while (i < len) {
        const lt = html.indexOf('<', i)
        if (lt === -1) return null
        if (html.startsWith('<!--', lt)) {
            const end = html.indexOf('-->', lt + 4)
            if (end === -1) return null
            i = end + 3
            continue
        }
        if (html.startsWith('<!', lt) || html.startsWith('<?', lt)) {
            const gt = html.indexOf('>', lt + 2)
            if (gt === -1) return null
            i = gt + 1
            continue
        }
        const m = /^<([a-zA-Z][a-zA-Z0-9-]*)((?:[^>"']|"[^"]*"|'[^']*')*)>/.exec(html.slice(lt))
        if (!m) {
            i = lt + 1
            continue
        }
        const name = m[1].toLowerCase()
        const tagEnd = lt + m[0].length
        if (name === target) {
            return { start: lt, end: tagEnd, full: m[0], attrs: m[2] }
        }
        if (RAW_TEXT_TAGS.has(name)) {
            const closeRe = new RegExp(`</${name}\\b[^>]*>`, 'i')
            const closeMatch = closeRe.exec(html.slice(tagEnd))
            if (!closeMatch) return null
            i = tagEnd + closeMatch.index + closeMatch[0].length
            continue
        }
        i = tagEnd
    }
    return null
}

const FALLBACK_DARK = {
    bg: '#0e1726',
    surface: '#132033',
    card: '#16253a',
    cardHover: '#1d324d',
    fg: '#e6edf3',
    muted: '#9db1c4',
    dim: '#7c92a6',
    border: '#243a54',
    accent: '#4da6ff',
    success: '#3ddc97',
    warning: '#f5b14c',
    danger: '#ff5c7a',
    chart1: '#25a5b6',
    chart2: '#6c6fe6',
    chart3: '#e0609f',
    fontSans: 'Inter, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
    fontMono: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
    fontDisplay: '"Space Grotesk", Inter, system-ui, sans-serif',
}

const FALLBACK_LIGHT = {
    bg: '#ffffff',
    surface: '#f6f8fa',
    card: '#ffffff',
    cardHover: '#eef2f6',
    fg: '#15202b',
    muted: '#536471',
    dim: '#6e7f8d',
    border: '#d8e0e8',
    accent: '#1a73e8',
    success: '#138a55',
    warning: '#b76e00',
    danger: '#d9304f',
    chart1: '#158a99',
    chart2: '#5558d6',
    chart3: '#c84285',
    fontSans: 'Inter, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
    fontMono: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
    fontDisplay: '"Space Grotesk", Inter, system-ui, sans-serif',
}

const frames = new Map() // HTMLIFrameElement -> { token, mode, name, container, app, lastSendAt }
const htmlCache = new Map() // "id/chat/name/rev" -> { text, title, rev }
const inflight = new Map() // "id/chat/name/rev" -> Promise
let bridgeListening = false
let observer = null
const pendingLazy = new WeakMap() // Element -> () => void

export function currentHostTheme() {
    if (typeof document !== 'undefined' && document.documentElement) {
        const t = document.documentElement.dataset && document.documentElement.dataset.theme
        if (t === 'light' || t === 'dark') return t
    }
    return 'dark'
}

export function readHostThemeVars(themeName = currentHostTheme()) {
    const fb = themeName === 'light' ? FALLBACK_LIGHT : FALLBACK_DARK
    let cs = null
    if (typeof getComputedStyle === 'function' && typeof document !== 'undefined' && document.documentElement) {
        try { cs = getComputedStyle(document.documentElement) } catch { cs = null }
    }
    const v = (name, fallback) => {
        if (!cs || typeof cs.getPropertyValue !== 'function') return fallback
        const raw = (cs.getPropertyValue(name) || '').trim()
        return raw || fallback
    }
    const bg = v('--ar-bg', fb.bg)
    const surface = v('--ar-surface', fb.surface)
    const raise = v('--ar-raise', fb.cardHover)
    const fg = v('--ar-fg', fb.fg)
    const muted = v('--ar-muted', fb.muted)
    const dim = v('--ar-dim', fb.dim)
    const border = v('--ar-line', fb.border)
    const accent = v('--ar-accent', fb.accent)
    const success = v('--ar-outcome-done', fb.success)
    const warning = v('--ar-outcome-refused', fb.warning)
    const danger = v('--ar-outcome-failed', fb.danger)
    return {
        '--bg': bg,
        '--background': bg,
        '--surface': surface,
        '--content': surface,
        '--card': surface,
        '--card-hover': raise,
        '--fg': fg,
        '--foreground': fg,
        '--muted': muted,
        '--muted-foreground': muted,
        '--dim': dim,
        '--border': border,
        '--card-border': border,
        '--accent': accent,
        '--primary': accent,
        '--primary-foreground': '#ffffff',
        '--success': success,
        '--warning': warning,
        '--danger': danger,
        '--error': danger,
        '--chart-1': v('--ar-chart-1', fb.chart1),
        '--chart-2': v('--ar-chart-2', fb.chart2),
        '--chart-3': v('--ar-chart-3', fb.chart3),
        '--font-sans': v('--ar-body', fb.fontSans),
        '--font-mono': v('--ar-mono', fb.fontMono),
        '--font-display': v('--ar-display', fb.fontDisplay),
        '--radius': '10px',
        '--radius-sm': '6px',
    }
}

function makeToken() {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
        return crypto.randomUUID()
    }
    return `wg-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`
}

function cssVarsBlock(vars) {
    return Object.entries(vars)
        .map(([k, val]) => `${k}:${String(val).replace(/[;<>]/g, '')};`)
        .join('')
}

export function buildSrcdoc(rawHtml, {
    theme = currentHostTheme(),
    locale = language(),
    mode = 'inline',
    token = makeToken(),
    vars = readHostThemeVars(theme),
} = {}) {
    const safeTheme = theme === 'light' ? 'light' : 'dark'
    const safeMode = mode === 'panel' ? 'panel' : 'inline'
    const safeLocale = locale === 'zh' ? 'zh' : 'en'
    const cleaned = String(rawHtml || '').replace(META_CSP_RE, '')

    const hostCss = [
        `:root{color-scheme:${safeTheme};${cssVarsBlock(vars)}}`,
        '*,*::before,*::after{box-sizing:border-box;}',
        safeMode === 'inline'
            ? 'html,body{margin:0;padding:0;background:transparent;color:var(--fg);font:400 14px/1.45 var(--font-sans);height:auto !important;min-height:0 !important;overflow-x:hidden;-webkit-font-smoothing:antialiased;}'
            : 'html,body{margin:0;padding:16px;background:var(--bg);color:var(--fg);font:400 14px/1.45 var(--font-sans);min-height:100%;-webkit-font-smoothing:antialiased;}',
        'button,input,select,textarea{font:inherit;color:inherit;}',
        'svg{max-width:100%;}',
    ].join('\n')

    const bridgeJs = `(() => {
const TOKEN = ${JSON.stringify(token)};
const MODE = ${JSON.stringify(safeMode)};
let curTheme = ${JSON.stringify(safeTheme)};
const curLocale = ${JSON.stringify(safeLocale)};
const listeners = new Set();
const _postMessage = window.parent && typeof window.parent.postMessage === 'function'
  ? window.parent.postMessage.bind(window.parent)
  : null;
const _navUA = typeof Navigator !== 'undefined'
  ? (Object.getOwnPropertyDescriptor(Navigator.prototype, 'userActivation') || {}).get
  : null;
const _uaActive = typeof UserActivation !== 'undefined'
  ? (Object.getOwnPropertyDescriptor(UserActivation.prototype, 'isActive') || {}).get
  : null;
const _hasUserGesture = () => {
  try {
    const ua = _navUA ? _navUA.call(navigator) : navigator.userActivation;
    if (!ua) return false;
    return Boolean(_uaActive ? _uaActive.call(ua) : ua.isActive);
  } catch { return false; }
};
const post = (payload) => {
  if (!_postMessage) return;
  try {
    const msg = { ch: 'harness-widget', token: TOKEN, type: payload.type };
    if (payload.text !== undefined) msg.text = payload.text;
    if (payload.userGesture !== undefined) msg.userGesture = payload.userGesture;
    if (payload.height !== undefined) msg.height = payload.height;
    _postMessage(msg, '*');
  } catch {}
};
Object.defineProperty(window, 'harness', {
  configurable: false,
  enumerable: true,
  value: Object.freeze({
    get theme() { return curTheme; },
    get locale() { return curLocale; },
    get mode() { return MODE; },
    draft(text) { post({ type: 'draft', text: String(text == null ? '' : text) }); },
    send(text) {
      post({ type: 'send', text: String(text == null ? '' : text), userGesture: _hasUserGesture() });
    },
    onThemeChange(fn) {
      if (typeof fn === 'function') listeners.add(fn);
      return () => listeners.delete(fn);
    },
  }),
});
const applyTheme = (nextTheme, nextVars) => {
  curTheme = nextTheme === 'light' ? 'light' : 'dark';
  const root = document.documentElement;
  root.dataset.theme = curTheme;
  root.classList.toggle('light', curTheme === 'light');
  root.classList.toggle('dark', curTheme === 'dark');
  root.style.colorScheme = curTheme;
  if (nextVars && typeof nextVars === 'object') {
    for (const [k, v] of Object.entries(nextVars)) {
      if (k.startsWith('--')) root.style.setProperty(k, String(v));
    }
  }
  const ev = new CustomEvent('themechange', { detail: { theme: curTheme } });
  window.dispatchEvent(ev);
  for (const fn of listeners) { try { fn(curTheme); } catch {} }
};
window.addEventListener('message', (e) => {
  const d = e && e.data;
  if (!d || d.ch !== 'harness-widget' || d.token !== TOKEN) return;
  if (d.type === 'theme') applyTheme(d.theme, d.vars);
});
if (MODE === 'inline') {
  let lastH = 0;
  let scheduled = false;
  const measure = () => {
    scheduled = false;
    const body = document.body;
    if (!body) return;
    const rectH = body.getBoundingClientRect ? body.getBoundingClientRect().height : 0;
    const h = Math.ceil(Math.max(body.scrollHeight || 0, rectH || 0));
    if (h > 0 && Math.abs(h - lastH) >= 1) {
      lastH = h;
      post({ type: 'resize', height: h });
    }
  };
  const schedule = () => {
    if (scheduled) return;
    scheduled = true;
    (typeof requestAnimationFrame === 'function' ? requestAnimationFrame : setTimeout)(measure, 0);
  };
  const boot = () => {
    measure();
    if (typeof ResizeObserver === 'function' && document.body) {
      const ro = new ResizeObserver(schedule);
      ro.observe(document.body);
    }
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot, { once: true });
  else boot();
  window.addEventListener('load', schedule, { once: true });
}
})();`

    // Escape any accidental </script> sequence inside JSON-serialized strings (belt-and-suspenders)
    const safeBridgeJs = bridgeJs.replace(/<\/script/gi, '<\\/script')
    const headInjection = `<meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${WIDGET_CSP}"><style data-harness-host>${hostCss}</style><script data-harness-host>${safeBridgeJs}</script>`

    const headTag = findRealOpenTag(cleaned, 'head')
    if (headTag) {
        let withTheme = cleaned
        let offset = 0
        const htmlTag = findRealOpenTag(cleaned, 'html')
        if (htmlTag && !/data-theme=/i.test(htmlTag.attrs)) {
            const replacement = `<html${htmlTag.attrs} data-theme="${safeTheme}" class="${safeTheme}">`
            withTheme = cleaned.slice(0, htmlTag.start) + replacement + cleaned.slice(htmlTag.end)
            if (htmlTag.end <= headTag.start) {
                offset = replacement.length - htmlTag.full.length
            }
        }
        const insertAt = headTag.end + offset
        return `${withTheme.slice(0, insertAt)}\n${headInjection}\n${withTheme.slice(insertAt)}`
    }
    const htmlTag = findRealOpenTag(cleaned, 'html')
    if (htmlTag) {
        const open = /data-theme=/i.test(htmlTag.attrs)
            ? htmlTag.full
            : `<html${htmlTag.attrs} data-theme="${safeTheme}" class="${safeTheme}">`
        return `${cleaned.slice(0, htmlTag.start)}${open}<head>${headInjection}</head>${cleaned.slice(htmlTag.end)}`
    }
    const bodyContent = cleaned.replace(DOCTYPE_RE, '')
    return `<!DOCTYPE html><html lang="${safeLocale}" data-theme="${safeTheme}" class="${safeTheme}"><head>${headInjection}</head><body>${bodyContent}</body></html>`
}

export function clampInlineHeight(rawHeight) {
    const n = Number(rawHeight)
    if (!Number.isFinite(n) || n <= 0) return DEFAULT_INLINE_HEIGHT
    return Math.max(MIN_INLINE_HEIGHT, Math.min(MAX_INLINE_HEIGHT, Math.ceil(n)))
}

function pruneDisconnected() {
    for (const iframe of [...frames.keys()]) {
        if (!iframe.isConnected) frames.delete(iframe)
    }
}

export function handleHostMessage(e) {
    const data = e && e.data
    if (!data || data.ch !== 'harness-widget' || typeof data.token !== 'string') return false
    pruneDisconnected()
    let matchedIframe = null
    let entry = null
    for (const [iframe, info] of frames.entries()) {
        if (iframe.contentWindow && e.source === iframe.contentWindow) {
            matchedIframe = iframe
            entry = info
            break
        }
    }
    if (!matchedIframe || !entry || data.token !== entry.token) return false

    if (data.type === 'resize' && entry.mode === 'inline') {
        const raw = Number(data.height)
        if (!Number.isFinite(raw) || raw <= 0) return false
        const clamped = clampInlineHeight(raw)
        matchedIframe.style.height = `${clamped}px`
        if (entry.container && entry.container.classList) {
            entry.container.classList.toggle('is-capped', raw > MAX_INLINE_HEIGHT)
        }
        return true
    }

    if (data.type === 'draft') {
        const text = String(data.text || '').trim().slice(0, MAX_BRIDGE_TEXT)
        if (!text) return false
        if (entry.app && typeof entry.app.widgetDraft === 'function') {
            entry.app.widgetDraft(text)
            return true
        }
        return false
    }

    if (data.type === 'send') {
        if (data.userGesture !== true) return false
        const now = Date.now()
        if (now - entry.lastSendAt < SEND_COOLDOWN_MS) return false
        const text = String(data.text || '').trim().slice(0, MAX_BRIDGE_TEXT)
        if (!text) return false
        entry.lastSendAt = now
        if (entry.app && typeof entry.app.widgetSend === 'function') {
            entry.app.widgetSend(text)
            return true
        }
        return false
    }
    return false
}

function ensureBridge() {
    if (bridgeListening || typeof addEventListener !== 'function') return
    addEventListener('message', handleHostMessage)
    bridgeListening = true
}

export function syncWidgetThemes(themeName = currentHostTheme()) {
    pruneDisconnected()
    const vars = readHostThemeVars(themeName)
    for (const [iframe, entry] of frames.entries()) {
        if (!iframe.contentWindow) continue
        try {
            iframe.contentWindow.postMessage({
                ch: 'harness-widget',
                token: entry.token,
                type: 'theme',
                theme: themeName,
                vars,
            }, '*')
        } catch {
            // iframe may not have finished initializing yet
        }
    }
}

export function mountWidgetIframe(hostEl, { html, title = '', name = '', mode = 'inline', app = null, container = null }) {
    ensureBridge()
    pruneDisconnected()
    const token = makeToken()
    const theme = currentHostTheme()
    const iframe = document.createElement('iframe')
    iframe.className = mode === 'panel' ? 'wg-frame wg-frame-panel' : 'wg-frame'
    iframe.setAttribute('sandbox', WIDGET_SANDBOX)
    iframe.setAttribute('title', String(title || name || tt('交互卡片', 'Interactive widget')))
    iframe.setAttribute('loading', 'eager')
    iframe.setAttribute('referrerpolicy', 'no-referrer')
    if (mode === 'inline') {
        iframe.style.height = `${DEFAULT_INLINE_HEIGHT}px`
    }
    iframe.srcdoc = buildSrcdoc(html, { theme, locale: language(), mode, token })
    hostEl.innerHTML = ''
    hostEl.appendChild(iframe)
    frames.set(iframe, { token, mode, name, container: container || hostEl, app, lastSendAt: 0 })
    return { iframe, token }
}

function cachePut(key, value) {
    if (htmlCache.has(key)) htmlCache.delete(key)
    htmlCache.set(key, value)
    if (htmlCache.size > CACHE_LIMIT) {
        const oldest = htmlCache.keys().next().value
        if (oldest !== undefined) htmlCache.delete(oldest)
    }
}

async function fetchWidgetHtml(identity, chat, name, rev) {
    const key = `${identity}/${chat}/${name}/${rev || ''}`
    if (htmlCache.has(key)) return htmlCache.get(key)
    if (inflight.has(key)) return inflight.get(key)
    const p = (async () => {
        const data = await get('/api/app/artifact', { identity, chat, name })
        if (!data || typeof data.text !== 'string') {
            throw new Error(failed.get('/api/app/artifact') || tt('无法加载交互卡片', 'Failed to load interactive widget'))
        }
        const entry = { text: data.text, title: data.title || name, rev: data.rev || rev || '' }
        cachePut(key, entry)
        return entry
    })()
    inflight.set(key, p)
    try {
        return await p
    } finally {
        inflight.delete(key)
    }
}

function observeLazy(el, fn) {
    if (typeof IntersectionObserver !== 'function') {
        fn()
        return
    }
    if (!observer) {
        observer = new IntersectionObserver((entries) => {
            for (const item of entries) {
                if (!item.isIntersecting) continue
                const run = pendingLazy.get(item.target)
                if (run) {
                    pendingLazy.delete(item.target)
                    observer.unobserve(item.target)
                    run()
                }
            }
        }, { rootMargin: '320px 0px' })
    }
    pendingLazy.set(el, fn)
    observer.observe(el)
}

export function artifactRawUrl(identity, chat, name, rev = '') {
    const q = new URLSearchParams()
    if (identity) q.set('identity', identity)
    if (chat) q.set('chat', chat)
    if (name) q.set('name', name)
    q.set('raw', '1')
    if (rev) q.set('v', rev)
    const tok = sessionKey()
    if (tok) q.set('token', tok)
    return `/api/app/artifact?${q.toString()}`
}

export function placeFileRawUrl(app, relPath, baseDir = '') {
    const q = new URLSearchParams()
    if (app && app.identity && app.identity.id) q.set('identity', app.identity.id)
    const scope = app && typeof app.chatScope === 'function'
        ? app.chatScope(app.chat)
        : (app && app.isDraft && app.isDraft(app.chat) ? (app.draft && app.draft.place ? { place: app.draft.place } : {}) : (app && app.chat ? { chat: app.chat } : {}))
    if (scope.chat) q.set('chat', scope.chat)
    if (scope.place) q.set('place', scope.place)
    q.set('path', String(relPath || ''))
    if (baseDir) q.set('base_dir', String(baseDir))
    q.set('raw', '1')
    const tok = sessionKey()
    if (tok) q.set('token', tok)
    return `/api/app/place_file?${q.toString()}`
}

export function hydrateWidgets(root, app) {
    if (!root || !root.querySelectorAll || !app || !app.identity) return
    const id = app.identity.id
    const chat = app.chat

    // Hydrate inline safe image artifact cards via /api/app/artifact?raw=1 (never file:///).
    const imgCards = [...root.querySelectorAll('.pe.art-img-card[data-art-img-key]')]
    imgCards.forEach((card) => {
        const key = card.getAttribute('data-art-img-key') || ''
        const name = card.getAttribute('data-art-img-name') || ''
        const rev = card.getAttribute('data-art-img-rev') || ''
        const title = card.getAttribute('data-art-img-title') || name
        if (!key || !name) return
        const scopedKey = `${id}/${chat || ''}/${key}`
        if (card._artImgKey === scopedKey && card.querySelector('img.art-img')) return
        const stage = card.querySelector('.art-img-stage')
        if (!stage) return
        card._artImgKey = scopedKey
        const img = document.createElement('img')
        img.className = 'art-img'
        img.alt = title
        img.loading = 'lazy'
        img.src = artifactRawUrl(id, chat, name, rev)
        img.onerror = () => {
            if (!card.isConnected) return
            stage.innerHTML = `<div class="wg-err">${esc(tt('无法加载图片产物', 'Failed to load image artifact'))}</div>`
        }
        stage.innerHTML = ''
        stage.appendChild(img)
    })

    // Hydrate inline video artifact cards via /api/app/artifact?raw=1 (supports HTTP Range/206 seek).
    const vidCards = [...root.querySelectorAll('.pe.art-vid-card[data-art-vid-key]')]
    vidCards.forEach((card) => {
        const key = card.getAttribute('data-art-vid-key') || ''
        const name = card.getAttribute('data-art-vid-name') || ''
        const rev = card.getAttribute('data-art-vid-rev') || ''
        if (!key || !name) return
        const scopedKey = `${id}/${chat || ''}/${key}`
        if (card._artVidKey === scopedKey && card.querySelector('video.art-vid')) return
        const stage = card.querySelector('.art-vid-stage')
        if (!stage) return
        card._artVidKey = scopedKey
        const video = document.createElement('video')
        video.className = 'art-vid'
        video.controls = true
        video.preload = 'metadata'
        video.playsInline = true
        video.setAttribute('playsinline', '')
        video.src = artifactRawUrl(id, chat, name, rev)
        video.onerror = () => {
            if (!card.isConnected) return
            stage.innerHTML = `<div class="wg-err">${esc(tt('无法加载视频产物', 'Failed to load video artifact'))}</div>`
        }
        stage.innerHTML = ''
        stage.appendChild(video)
    })

    // Hydrate local Markdown images/videos in chat messages via /api/app/place_file?raw=1.
    const localMedia = [...root.querySelectorAll('[data-local-media]')]
    localMedia.forEach((el) => {
        const rawPath = el.getAttribute('data-local-media') || ''
        if (!rawPath) return
        const mediaKey = `${id}/${chat || ''}/${rawPath}`
        if (el._localMediaKey === mediaKey && el.getAttribute('src')) return
        el._localMediaKey = mediaKey
        el.setAttribute('src', placeFileRawUrl(app, rawPath))
        el.onerror = () => {
            if (!el.isConnected) return
            const btn = document.createElement('button')
            btn.type = 'button'
            btn.className = 'md-file'
            btn.dataset.act = 'open-file'
            btn.dataset.arg = rawPath
            btn.textContent = el.getAttribute('alt') || rawPath
            el.replaceWith(btn)
        }
    })

    const nodes = [...root.querySelectorAll('.pe.widget[data-widget-key]')]
    if (!nodes.length) {
        pruneDisconnected()
        return
    }
    const lastIdx = nodes.length - 1
    nodes.forEach((node, idx) => {
        const widgetKey = node.getAttribute('data-widget-key') || ''
        const name = node.getAttribute('data-widget-name') || ''
        const rev = node.getAttribute('data-widget-rev') || ''
        const title = node.getAttribute('data-widget-title') || name
        if (!name || !widgetKey) return
        const scopedWidgetKey = `${id}/${chat || ''}/${widgetKey}`
        if (node._widgetKey === scopedWidgetKey && node.querySelector('iframe.wg-frame')) return
        if (node._widgetLoading === scopedWidgetKey) return
        const body = node.querySelector('.wg-body')
        if (!body) return

        const mount = () => {
            if (!node.isConnected) return
            if (!app.identity || app.identity.id !== id || app.chat !== chat) return
            if (node._widgetKey === scopedWidgetKey && node.querySelector('iframe.wg-frame')) return
            node._widgetLoading = scopedWidgetKey
            fetchWidgetHtml(id, chat, name, rev)
                .then((data) => {
                    if (!node.isConnected) return
                    if (!app.identity || app.identity.id !== id || app.chat !== chat) return
                    if (node.getAttribute('data-widget-key') !== widgetKey) return
                    node._widgetKey = scopedWidgetKey
                    node._widgetLoading = ''
                    mountWidgetIframe(body, {
                        html: data.text,
                        title: title || data.title,
                        name,
                        mode: 'inline',
                        app,
                        container: node,
                    })
                })
                .catch((err) => {
                    if (!node.isConnected) return
                    if (!app.identity || app.identity.id !== id || app.chat !== chat) return
                    if (node.getAttribute('data-widget-key') !== widgetKey) return
                    node._widgetLoading = ''
                    body.innerHTML = `<div class="wg-err">${esc(err && err.message ? err.message : tt('无法加载交互卡片', 'Failed to load interactive widget'))}</div>`
                })
        }

        // Eagerly hydrate the newest widget so it appears immediately without waiting for IO callback
        if (idx === lastIdx) mount()
        else observeLazy(node, mount)
    })
}

export function _resetWidgetRegistryForTest() {
    frames.clear()
    htmlCache.clear()
    inflight.clear()
}

export function _registerWidgetFrameForTest(iframe, entry) {
    frames.set(iframe, entry)
}
