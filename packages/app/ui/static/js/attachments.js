// Unified attachment cards and native <dialog> preview modal for both composer
// attachments and sent message attachments (aligned with OpenCode attachment-card
// and Claude/Codex uniform card geometry + in-app preview).
import { esc, tt } from './i18n.js'
import { icon } from './icons.js'
import { ic, copy, copyImage, closeMenu, menuOpen } from './ui.js'
import { sessionKey } from './api.js'
import { onEscape } from './keys.js'
import { markdown } from './markdown.js'

const IMAGE_EXT = /\.(?:png|jpe?g|gif|webp|bmp|avif|svg)$/i
const VIDEO_EXT = /\.(?:mp4|webm|ogv|mov|avi|mkv)$/i
const AUDIO_EXT = /\.(?:mp3|m4a|aac|wav|oga|ogg|flac)$/i
const PDF_EXT = /\.pdf$/i
const MARKDOWN_EXT = /\.(?:md|markdown|mdx)$/i
const JSON_EXT = /\.(?:json|jsonc|jsonl)$/i
const TEXT_EXT = /\.(?:txt|log|csv|tsv|json|jsonc|jsonl|md|markdown|mdx|py|js|mjs|cjs|ts|tsx|jsx|rs|go|java|kt|c|h|cc|cpp|hpp|cs|rb|php|sh|bash|zsh|ps1|bat|cmd|sql|toml|yaml|yml|ini|cfg|conf|env|xml|html|htm|css|scss|less|svg|dockerfile|makefile|gitignore|gitattributes|lock|diff|patch)$/i
const MAX_PREVIEW_BYTES = 512 * 1024

const EXT_HLJS = {
    js: 'javascript', mjs: 'javascript', cjs: 'javascript', jsx: 'javascript',
    ts: 'typescript', tsx: 'typescript', py: 'python', rs: 'rust', go: 'go',
    sh: 'bash', bash: 'bash', zsh: 'bash', ps1: 'powershell', yml: 'yaml',
    yaml: 'yaml', json: 'json', jsonc: 'json', toml: 'ini', md: 'markdown',
    html: 'xml', htm: 'xml', xml: 'xml', svg: 'xml', css: 'css', sql: 'sql',
    diff: 'diff', patch: 'diff', c: 'c', h: 'c', cpp: 'cpp', cc: 'cpp', hpp: 'cpp',
}

export function isImageAttachment(item) {
    if (!item || typeof item !== 'object') return false
    const mime = String(item.mime || item.type || '').toLowerCase()
    if (mime.startsWith('image/')) return true
    return IMAGE_EXT.test(String(item.name || ''))
}

export function isVideoAttachment(item) {
    if (!item || typeof item !== 'object') return false
    const mime = String(item.mime || item.type || '').toLowerCase().split(';')[0].trim()
    if (mime.startsWith('video/')) return true
    return VIDEO_EXT.test(String(item.name || ''))
}

export function isAudioAttachment(item) {
    if (!item || typeof item !== 'object') return false
    const mime = String(item.mime || item.type || '').toLowerCase().split(';')[0].trim()
    if (mime.startsWith('audio/')) return true
    return AUDIO_EXT.test(String(item.name || ''))
}

export function attachmentExt(item) {
    const name = String((item && item.name) || '').trim()
    const base = name.split(/[\\/]/).pop() || ''
    const dot = base.lastIndexOf('.')
    if (dot > 0 && dot < base.length - 1) {
        return base.slice(dot + 1).toLowerCase().slice(0, 6)
    }
    const mime = String((item && (item.mime || item.type)) || '').toLowerCase().split(';')[0]
    if (mime === 'application/json') return 'json'
    if (mime === 'application/pdf') return 'pdf'
    if (mime === 'text/markdown') return 'md'
    if (mime === 'text/plain') return 'txt'
    if (mime.startsWith('image/')) return mime.slice(6).replace('jpeg', 'jpg').replace('svg+xml', 'svg').slice(0, 6)
    if (mime.startsWith('video/')) return mime.slice(6).replace('quicktime', 'mov').replace('x-msvideo', 'avi').replace('x-matroska', 'mkv').slice(0, 6)
    if (mime.startsWith('audio/')) return mime.slice(6).replace('mpeg', 'mp3').replace('x-wav', 'wav').slice(0, 6)
    return ''
}

export function attachmentKind(item) {
    if (!item || typeof item !== 'object') return 'binary'
    if (isImageAttachment(item)) return 'image'
    if (isVideoAttachment(item)) return 'video'
    if (isAudioAttachment(item)) return 'audio'
    const mime = String(item.mime || item.type || '').toLowerCase().split(';')[0].trim()
    const name = String(item.name || '')
    if (mime === 'application/pdf' || PDF_EXT.test(name)) return 'pdf'
    if (mime === 'text/markdown' || MARKDOWN_EXT.test(name)) return 'markdown'
    if (
        mime.startsWith('text/')
        || mime === 'application/json'
        || mime === 'application/xml'
        || mime === 'application/javascript'
        || mime === 'application/x-yaml'
        || mime === 'application/toml'
        || mime.endsWith('+json')
        || mime.endsWith('+xml')
        || TEXT_EXT.test(name)
    ) return 'text'
    return 'binary'
}

function extTone(ext, kind) {
    if (kind === 'image') return 'img'
    if (kind === 'video') return 'vid'
    if (kind === 'audio') return 'aud'
    if (kind === 'pdf') return 'pdf'
    if (kind === 'markdown') return 'doc'
    if (['json', 'jsonc', 'jsonl', 'toml', 'yaml', 'yml', 'xml', 'csv'].includes(ext)) return 'data'
    if (['py', 'js', 'mjs', 'ts', 'tsx', 'jsx', 'rs', 'go', 'c', 'cpp', 'java', 'sh', 'ps1', 'sql', 'css', 'html'].includes(ext)) return 'code'
    if (['zip', 'tar', 'gz', '7z', 'rar'].includes(ext)) return 'arc'
    if (['mp4', 'webm', 'mov', 'avi', 'mkv', 'ogv'].includes(ext)) return 'vid'
    if (['mp3', 'm4a', 'aac', 'wav', 'flac', 'ogg', 'oga'].includes(ext)) return 'aud'
    return 'file'
}

export function attachmentUrl(item, ctx = {}) {
    if (!item || typeof item !== 'object') return ''
    if (item.previewUrl) return item.previewUrl
    if (ctx.handoffUrls && item.id && ctx.handoffUrls[item.id]) return ctx.handoffUrls[item.id]
    const tok = sessionKey()
    const appendToken = (u) => {
        if (!u || !tok || u.startsWith('blob:') || u.startsWith('data:') || /[?&]token=/.test(u)) return u
        return `${u}${u.includes('?') ? '&' : '?'}token=${encodeURIComponent(tok)}`
    }
    if (item.url) return appendToken(String(item.url))
    if (item.id) {
        const q = new URLSearchParams()
        if (ctx.identity) q.set('identity', ctx.identity)
        if (ctx.chat) q.set('chat', ctx.chat)
        const qs = q.toString()
        return appendToken(`/api/app/attachments/${encodeURIComponent(item.id)}${qs ? '?' + qs : ''}`)
    }
    return ''
}

export function formatBytes(n) {
    const v = Number(n || 0)
    if (!v || v < 0) return ''
    if (v < 1024) return `${v} B`
    if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} KB`
    return `${(v / (1024 * 1024)).toFixed(1)} MB`
}

function cardMetaLine(item, state = 'ready') {
    if (state === 'uploading') return tt('上传中…', 'Uploading…')
    if (state === 'failed') return tt('上传失败', 'Upload failed')
    const ext = attachmentExt(item).toUpperCase()
    const sz = formatBytes(item.size)
    return [ext || tt('文件', 'FILE'), sz].filter(Boolean).join(' · ')
}

function cardMediaHtml(item, url, state = 'ready') {
    const img = isImageAttachment(item)
    if (img && url) {
        return `<span class="att-media is-img">`
            + `<img src="${esc(url)}" alt="${esc(item.name || '')}" loading="lazy">`
            + (state === 'uploading' ? '<span class="att-spin"></span>' : '')
            + `</span>`
    }
    const ext = attachmentExt(item)
    const kind = attachmentKind(item)
    const tone = extTone(ext, kind)
    const badge = ext ? `<span class="att-ext">${esc(ext.toUpperCase())}</span>` : icon(img ? 'image' : 'file', 16)
    return `<span class="att-media is-${esc(tone)}">`
        + badge
        + (state === 'uploading' ? '<span class="att-spin"></span>' : '')
        + `</span>`
}

export function renderAttachments(items, mode = 'message', ctx = {}) {
    const list = Array.isArray(items) ? items : []
    if (mode === 'composer') {
        return list.map((f, i) => {
            const url = attachmentUrl(f, ctx)
            const state = f.state || 'ready'
            const tip = f.problem ? ` data-tip="${esc([f.problem.error, f.problem.fix].filter(Boolean).join(' '))}"` : ''
            const retryBtn = state === 'failed'
                ? ic('retry', tt('重试上传', 'Retry upload'), { act: 'attach-retry', cls: 'att-retry', attrs: `data-arg="${i}"` })
                : ''
            const rmBtn = `<button type="button" class="att-rm" data-act="attach-remove" data-arg="${i}" aria-label="${esc(tt(`移除 ${f.name}`, `Remove ${f.name}`))}">${icon('close', 11)}</button>`
            const name = f.name || tt('文件', 'file')
            const sub = cardMetaLine(f, state)
            const canPreview = Boolean(f.file || url)
            const mainOpen = canPreview
                ? `<button type="button" class="att-card-main" data-act="att-preview" data-scope="composer" data-idx="${i}" aria-label="${esc(tt(`预览 ${name}`, `Preview ${name}`))}" title="${esc(name)}">`
                : `<div class="att-card-main" title="${esc(name)}">`
            const mainClose = canPreview ? '</button>' : '</div>'
            return `<div class="att-card ${esc(state)}"${tip}>`
                + mainOpen
                + cardMediaHtml(f, url, state)
                + `<span class="att-meta"><span class="att-name">${esc(name)}</span><small class="att-sub">${esc(sub)}</small></span>`
                + mainClose
                + retryBtn + rmBtn
                + `</div>`
        }).join('')
    }

    const images = []
    const files = []
    for (const raw of list) {
        const f = typeof raw === 'string' ? { name: raw } : (raw || {})
        const img = isImageAttachment(f)
        const url = attachmentUrl(f, ctx)
        const entry = {
            name: f.name || (img ? 'image' : 'file'),
            url,
            size: f.size,
            mime: f.mime || f.type || '',
            ...(f.local_path ? { local_path: f.local_path } : {}),
        }
        if (img) {
            images.push(entry)
        } else {
            files.push(entry)
        }
    }

    const allPreview = [...images.filter((im) => Boolean(im.url)), ...files.filter((f) => Boolean(f.url))]
    const allJson = allPreview.length ? esc(JSON.stringify(allPreview)) : ''
    let previewCursor = 0
    const imagesHtml = images.length
        ? `<div class="msg-att-images" data-lightbox-group="${allJson}">`
            + images.map((im) => {
                if (im.url) {
                    const idx = previewCursor++
                    return `<button type="button" class="msg-att-img" data-act="att-lightbox" data-idx="${idx}" aria-label="${esc(tt(`查看大图 ${im.name}`, `View image ${im.name}`))}" title="${esc(im.name)}">`
                        + `<img src="${esc(im.url)}" alt="${esc(im.name)}" loading="lazy" data-att-img>`
                        + `<span class="msg-att-broken" hidden>${icon('image', 14)}<span>${esc(im.name)}</span></span>`
                        + `</button>`
                }
                return `<div class="msg-att-img broken" title="${esc(im.name)}">`
                    + `<span class="msg-att-broken">${icon('image', 14)}<span>${esc(im.name)}</span></span>`
                    + `</div>`
            }).join('')
            + `</div>`
        : ''
    const filesHtml = files.length
        ? `<div class="msg-att-files" data-lightbox-group="${allJson}">`
            + files.map((f) => {
                const sub = cardMetaLine(f, 'ready')
                const body = cardMediaHtml(f, f.url, 'ready')
                    + `<span class="att-meta"><span class="att-name">${esc(f.name)}</span><small class="att-sub">${esc(sub)}</small></span>`
                if (f.url) {
                    const idx = previewCursor++
                    return `<button type="button" class="att-card msg-att-card" data-act="att-preview" data-idx="${idx}" aria-label="${esc(tt(`预览 ${f.name}`, `Preview ${f.name}`))}" title="${esc(f.name)}">${body}</button>`
                }
                return `<div class="att-card msg-att-card is-static" title="${esc(f.name)}">${body}</div>`
            }).join('')
            + `</div>`
        : ''

    return { imagesHtml, filesHtml }
}

const LB_ZOOM_MIN = 0.25
const LB_ZOOM_MAX = 4.0
const LB_ZOOM_STEP = 0.25

export function clampLightboxZoom(z) {
    const n = Number(z)
    if (!Number.isFinite(n)) return 1
    return Math.round(Math.max(LB_ZOOM_MIN, Math.min(LB_ZOOM_MAX, n)) * 100) / 100
}

export function stepLightboxRotation(deg, delta = 90) {
    const n = Number(deg)
    const base = Number.isFinite(n) ? n : 0
    const step = Number.isFinite(Number(delta)) ? Number(delta) : 90
    return (((base + step) % 360) + 360) % 360
}

let dlg = null
let urlDlg = null
let lbItems = []
let lbIndex = 0
let lbRenderSeq = 0
let lbRawMode = false
let lbCurrentText = null
let lbCurrentImageUrl = ''
let lbZoom = 1
let lbRotation = 0
let lbPanX = 0
let lbPanY = 0
let lbDragging = false
let lbDragMoved = false
let lbDragStartX = 0
let lbDragStartY = 0
let lbDragBaseX = 0
let lbDragBaseY = 0
let lbTempUrls = []
let mounted = false

function revokeTempUrls() {
    for (const u of lbTempUrls) {
        try { URL.revokeObjectURL(u) } catch { /* ignore */ }
    }
    lbTempUrls = []
}

function applyImageTransform() {
    if (!dlg) return
    const img = dlg.querySelector('.lb-img')
    const pct = dlg.querySelector('.lb-zoom-pct')
    const outBtn = dlg.querySelector('.lb-zoom-out')
    const inBtn = dlg.querySelector('.lb-zoom-in')
    if (lbZoom <= 1) { lbPanX = 0; lbPanY = 0 }
    if (img) {
        img.style.transform = lbZoom === 1 && lbPanX === 0 && lbPanY === 0 && lbRotation === 0
            ? ''
            : `translate(${lbPanX}px, ${lbPanY}px) scale(${lbZoom}) rotate(${lbRotation}deg)`
        img.classList.toggle('is-zoomed', lbZoom > 1)
        img.classList.toggle('is-dragging', lbDragging)
    }
    if (pct) pct.textContent = `${Math.round(lbZoom * 100)}%`
    if (outBtn) outBtn.disabled = lbZoom <= LB_ZOOM_MIN
    if (inBtn) inBtn.disabled = lbZoom >= LB_ZOOM_MAX
}

function setLightboxZoom(next) {
    lbZoom = clampLightboxZoom(next)
    applyImageTransform()
}

function rotateLightbox(delta = 90) {
    lbRotation = stepLightboxRotation(lbRotation, delta)
    applyImageTransform()
}

function resetLightboxZoom() {
    lbZoom = 1
    lbRotation = 0
    lbPanX = 0
    lbPanY = 0
    lbDragging = false
    applyImageTransform()
}

export function closeLightbox() {
    if (urlDlg && urlDlg.open) {
        if (menuOpen()) { closeMenu(true); return true }
        urlDlg.close()
        return true
    }
    if (!dlg || !dlg.open) return false
    if (menuOpen()) { closeMenu(true); return true }
    dlg.close()
    return true
}

export function mountAttachments() {
    if (mounted || typeof document === 'undefined') return
    mounted = true
    onEscape(10, closeLightbox)
    document.addEventListener('error', (e) => {
        const img = e.target
        if (!img || img.tagName !== 'IMG' || !img.hasAttribute('data-att-img')) return
        img.hidden = true
        const broken = img.parentElement && img.parentElement.querySelector('.msg-att-broken')
        if (broken) broken.hidden = false
        if (img.parentElement) img.parentElement.classList.add('broken')
    }, true)
}

function ensureLightbox() {
    if (dlg) {
        if (!dlg.isConnected) document.body.appendChild(dlg)
        return dlg
    }
    dlg = document.createElement('dialog')
    dlg.className = 'att-lightbox'
    dlg.setAttribute('aria-label', tt('附件预览', 'Attachment preview'))
    dlg.innerHTML = `<div class="lb-frame">
        <div class="lb-head">
            <span class="lb-title"></span>
            <span class="lb-meta"></span>
            <span class="lb-count"></span>
            <button type="button" class="lb-act lb-mode" hidden></button>
            <button type="button" class="lb-act lb-copy" hidden>${icon('copy', 13)}<span>${esc(tt('复制', 'Copy'))}</span></button>
            <a class="lb-act lb-dl" hidden rel="noopener noreferrer">${icon('download', 13)}<span>${esc(tt('下载', 'Download'))}</span></a>
            <button type="button" class="pg-ic lb-close" aria-label="${esc(tt('关闭', 'Close'))}">${icon('close', 15)}</button>
        </div>
        <div class="lb-stage">
            <button type="button" class="lb-nav prev" aria-label="${esc(tt('上一个', 'Previous'))}">${icon('left', 18)}</button>
            <div class="lb-view"></div>
            <button type="button" class="lb-nav next" aria-label="${esc(tt('下一个', 'Next'))}">${icon('right', 18)}</button>
            <div class="lb-zoom-bar" hidden>
                <button type="button" class="lb-zbtn lb-zoom-out" aria-label="${esc(tt('缩小', 'Zoom out'))}">${icon('minus', 14)}</button>
                <button type="button" class="lb-zbtn lb-zoom-pct" aria-label="${esc(tt('重置缩放', 'Reset zoom'))}">100%</button>
                <button type="button" class="lb-zbtn lb-zoom-in" aria-label="${esc(tt('放大', 'Zoom in'))}">${icon('plus', 14)}</button>
                <button type="button" class="lb-zbtn lb-rotate-left" aria-label="${esc(tt('逆时针旋转 90°', 'Rotate left 90°'))}" data-tip="${esc(tt('逆时针旋转 90°', 'Rotate left 90°'))}">${icon('rotateLeft', 14)}</button>
                <button type="button" class="lb-zbtn lb-rotate-right" aria-label="${esc(tt('顺时针旋转 90°', 'Rotate right 90°'))}" data-tip="${esc(tt('顺时针旋转 90°', 'Rotate right 90°'))}" data-keys="R">${icon('rotateRight', 14)}</button>
            </div>
        </div>
    </div>`
    dlg.addEventListener('click', (e) => {
        if (lbDragMoved) { lbDragMoved = false; return }
        if (e.target.closest('.menu')) return
        if (e.target === dlg) { dlg.close(); return }
        if (dlg.classList.contains('is-image') && (e.target.classList.contains('lb-stage') || e.target.classList.contains('lb-view'))) {
            dlg.close()
            return
        }
        if (e.target.closest('.lb-close')) { dlg.close(); return }
        if (e.target.closest('.lb-nav.prev')) { stepLightbox(-1); return }
        if (e.target.closest('.lb-nav.next')) { stepLightbox(1); return }
        if (e.target.closest('.lb-zoom-out')) { setLightboxZoom(lbZoom - LB_ZOOM_STEP); return }
        if (e.target.closest('.lb-zoom-in')) { setLightboxZoom(lbZoom + LB_ZOOM_STEP); return }
        if (e.target.closest('.lb-zoom-pct')) { resetLightboxZoom(); return }
        if (e.target.closest('.lb-rotate-left')) { rotateLightbox(-90); return }
        if (e.target.closest('.lb-rotate-right')) { rotateLightbox(90); return }
        if (e.target.closest('.lb-copy')) {
            if (lbCurrentImageUrl) copyImage(lbCurrentImageUrl)
            else if (lbCurrentText !== null) copy(lbCurrentText, tt('已复制文件内容', 'File content copied'))
            return
        }
        if (e.target.closest('.lb-mode')) {
            lbRawMode = !lbRawMode
            paintLightbox()
            return
        }
    })
    dlg.addEventListener('dblclick', (e) => {
        if (!dlg.classList.contains('is-image')) return
        if (!e.target.closest('.lb-img')) return
        if (lbZoom > 1) resetLightboxZoom()
        else setLightboxZoom(2)
    })
    dlg.addEventListener('wheel', (e) => {
        if (!dlg.classList.contains('is-image')) return
        if (!e.target.closest('.lb-stage')) return
        e.preventDefault()
        setLightboxZoom(lbZoom + (e.deltaY < 0 ? LB_ZOOM_STEP : -LB_ZOOM_STEP))
    }, { passive: false })
    dlg.addEventListener('mousedown', (e) => {
        if (e.button !== 0 || !dlg.classList.contains('is-image') || lbZoom <= 1) return
        if (!e.target.closest('.lb-img')) return
        e.preventDefault()
        lbDragging = true
        lbDragMoved = false
        lbDragStartX = e.clientX
        lbDragStartY = e.clientY
        lbDragBaseX = lbPanX
        lbDragBaseY = lbPanY
        applyImageTransform()
    })
    dlg.addEventListener('mousemove', (e) => {
        if (!lbDragging) return
        const dx = e.clientX - lbDragStartX
        const dy = e.clientY - lbDragStartY
        if (Math.abs(dx) > 3 || Math.abs(dy) > 3) lbDragMoved = true
        lbPanX = lbDragBaseX + dx
        lbPanY = lbDragBaseY + dy
        applyImageTransform()
    })
    const stopDrag = () => {
        if (!lbDragging) return
        lbDragging = false
        applyImageTransform()
    }
    dlg.addEventListener('mouseup', stopDrag)
    dlg.addEventListener('mouseleave', stopDrag)
    dlg.addEventListener('close', () => {
        closeMenu()
        lbRenderSeq += 1
        lbCurrentText = null
        lbCurrentImageUrl = ''
        resetLightboxZoom()
        revokeTempUrls()
    })
    dlg.addEventListener('cancel', (e) => {
        e.preventDefault()
        if (closeMenu(true)) return
        dlg.close()
    })
    dlg.addEventListener('keydown', (e) => {
        if (menuOpen()) return
        if (e.key === 'ArrowLeft') { e.preventDefault(); stepLightbox(-1) }
        else if (e.key === 'ArrowRight') { e.preventDefault(); stepLightbox(1) }
        else if (dlg.classList.contains('is-image') && (e.key === '+' || e.key === '=')) { e.preventDefault(); setLightboxZoom(lbZoom + LB_ZOOM_STEP) }
        else if (dlg.classList.contains('is-image') && e.key === '-') { e.preventDefault(); setLightboxZoom(lbZoom - LB_ZOOM_STEP) }
        else if (dlg.classList.contains('is-image') && e.key === '0') { e.preventDefault(); resetLightboxZoom() }
        else if (dlg.classList.contains('is-image') && (e.key === 'r' || e.key === 'R')) { e.preventDefault(); rotateLightbox(e.shiftKey ? -90 : 90) }
    })
    document.body.appendChild(dlg)
    return dlg
}

function itemObjectUrl(cur, pdf) {
    if (cur.url && (!pdf || /^\/api\/app\/attachments(?:\/[A-Za-z0-9_-]+)?(?:\?|$)/.test(cur.url))) return cur.url
    const blob = pdf && cur.file instanceof Blob ? cur.file.slice(0, cur.file.size, 'application/pdf') : cur.file
    if (blob && typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') {
        const u = URL.createObjectURL(blob)
        lbTempUrls.push(u)
        return u
    }
    return ''
}

async function loadTextContent(cur) {
    let text = ''
    let truncated = false
    if (cur.file && typeof cur.file.slice === 'function') {
        if (cur.file.size > MAX_PREVIEW_BYTES) truncated = true
        const blob = truncated ? cur.file.slice(0, MAX_PREVIEW_BYTES) : cur.file
        text = await blob.text()
    } else if (cur.url) {
        const resp = await fetch(cur.url)
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
        const buf = await resp.arrayBuffer()
        if (buf.byteLength > MAX_PREVIEW_BYTES) {
            truncated = true
            text = new TextDecoder('utf-8', { fatal: false }).decode(buf.slice(0, MAX_PREVIEW_BYTES))
        } else {
            text = new TextDecoder('utf-8', { fatal: false }).decode(buf)
        }
    } else {
        throw new Error(tt('无法读取该附件内容', 'Attachment content is unavailable'))
    }
    return { text, truncated }
}

function highlightCode(text, ext) {
    const hljs = typeof window !== 'undefined' ? window.hljs : null
    if (hljs && text.length <= 200_000) {
        try {
            const lang = EXT_HLJS[ext]
            if (lang && hljs.getLanguage && hljs.getLanguage(lang)) {
                return hljs.highlight(text, { language: lang, ignoreIllegals: true }).value
            }
        } catch { /* fall through to escaped text */ }
    }
    return esc(text)
}

function renderBinaryFallback(cur, dlUrl) {
    const ext = attachmentExt(cur).toUpperCase() || tt('文件', 'FILE')
    const meta = [cur.mime || '', formatBytes(cur.size)].filter(Boolean).join(' · ')
    return `<div class="lb-binary">`
        + `<span class="att-media is-${esc(extTone(attachmentExt(cur), 'binary'))} lb-bin-icon"><span class="att-ext">${esc(ext)}</span></span>`
        + `<b>${esc(cur.name || tt('文件', 'File'))}</b>`
        + (meta ? `<small>${esc(meta)}</small>` : '')
        + (dlUrl ? `<a class="b lb-bin-dl" href="${esc(dlUrl)}" download="${esc(cur.name || 'file')}" rel="noopener noreferrer">${icon('download', 13)}<span>${esc(tt('下载文件', 'Download file'))}</span></a>` : '')
        + `</div>`
}

async function paintLightbox() {
    if (!dlg || !lbItems.length) return
    const seq = ++lbRenderSeq
    lbCurrentText = null
    lbCurrentImageUrl = ''
    resetLightboxZoom()

    dlg.setAttribute('aria-label', tt('附件预览', 'Attachment preview'))
    const closeBtn = dlg.querySelector('.lb-close')
    const prevBtn = dlg.querySelector('.lb-nav.prev')
    const nextBtn = dlg.querySelector('.lb-nav.next')
    const modeBtn = dlg.querySelector('.lb-mode')
    const copyBtn = dlg.querySelector('.lb-copy')
    const dlLink = dlg.querySelector('.lb-dl')
    const zoomBar = dlg.querySelector('.lb-zoom-bar')
    const metaEl = dlg.querySelector('.lb-meta')
    const view = dlg.querySelector('.lb-view')
    const frame = dlg.querySelector('.lb-frame')

    if (closeBtn) closeBtn.setAttribute('aria-label', tt('关闭', 'Close'))
    if (prevBtn) prevBtn.setAttribute('aria-label', tt('上一个', 'Previous'))
    if (nextBtn) nextBtn.setAttribute('aria-label', tt('下一个', 'Next'))

    const cur = lbItems[lbIndex] || lbItems[0]
    const kind = attachmentKind(cur)
    const ext = attachmentExt(cur)
    const dlUrl = itemObjectUrl(cur, kind === 'pdf')
    const isImage = kind === 'image' && !!dlUrl

    dlg.querySelector('.lb-title').textContent = cur.name || ''
    const baseMeta = cardMetaLine(cur, 'ready')
    metaEl.textContent = baseMeta
    const multi = lbItems.length > 1
    dlg.querySelector('.lb-count').textContent = multi ? `${lbIndex + 1} / ${lbItems.length}` : ''
    prevBtn.hidden = !multi
    nextBtn.hidden = !multi

    if (dlUrl) {
        dlLink.hidden = false
        dlLink.href = dlUrl
        dlLink.setAttribute('download', cur.name || 'attachment')
    } else {
        dlLink.hidden = true
    }

    modeBtn.hidden = kind !== 'markdown'
    if (kind === 'markdown') {
        modeBtn.textContent = lbRawMode ? tt('渲染视图', 'Rendered') : tt('源码', 'Raw')
    }
    copyBtn.hidden = !isImage
    if (copyBtn) {
        const labelSpan = copyBtn.querySelector('span')
        if (labelSpan) labelSpan.textContent = isImage ? tt('复制图片', 'Copy image') : tt('复制', 'Copy')
    }
    if (zoomBar) zoomBar.hidden = !isImage
    const isMedia = kind === 'video' || kind === 'audio'
    dlg.classList.toggle('is-image', isImage)
    dlg.classList.toggle('is-media', isMedia)
    frame.classList.toggle('is-image', isImage)
    frame.classList.toggle('is-media', isMedia)
    frame.classList.toggle('is-doc', kind === 'text' || kind === 'markdown' || kind === 'pdf')

    if (kind === 'image') {
        if (!dlUrl) {
            view.innerHTML = renderBinaryFallback(cur, '')
            return
        }
        lbCurrentImageUrl = dlUrl
        view.innerHTML = `<img class="lb-img" src="${esc(dlUrl)}" alt="${esc(cur.name || '')}" draggable="false">`
        const img = view.querySelector('.lb-img')
        if (img) {
            const stampDims = () => {
                if (seq !== lbRenderSeq || !img.naturalWidth || !img.naturalHeight) return
                const dims = `${img.naturalWidth} × ${img.naturalHeight}`
                metaEl.textContent = baseMeta ? `${baseMeta} · ${dims}` : dims
            }
            if (img.complete && img.naturalWidth) stampDims()
            else img.addEventListener('load', stampDims, { once: true })
            img.addEventListener('error', () => {
                if (seq !== lbRenderSeq) return
                view.innerHTML = renderBinaryFallback(cur, dlUrl)
            }, { once: true })
        }
        applyImageTransform()
        return
    }

    if (kind === 'video' || kind === 'audio') {
        if (!dlUrl) {
            view.innerHTML = renderBinaryFallback(cur, '')
            return
        }
        const tag = kind === 'video' ? 'video' : 'audio'
        view.innerHTML = `<${tag} class="lb-${tag}" src="${esc(dlUrl)}" controls preload="metadata" playsinline></${tag}>`
        const media = view.querySelector(`.lb-${tag}`)
        if (media) {
            media.addEventListener('error', () => {
                if (seq !== lbRenderSeq) return
                view.innerHTML = renderBinaryFallback(cur, dlUrl)
            }, { once: true })
        }
        return
    }

    if (kind === 'pdf') {
        if (!dlUrl || globalThis.navigator?.pdfViewerEnabled === false) {
            view.innerHTML = renderBinaryFallback(cur, dlUrl)
            return
        }
        view.innerHTML = `<iframe class="lb-pdf" src="${esc(dlUrl)}" title="${esc(cur.name || 'PDF')}" referrerpolicy="no-referrer"></iframe>`
        return
    }

    if (kind === 'binary') {
        view.innerHTML = renderBinaryFallback(cur, dlUrl)
        return
    }

    // Text / JSON / Code / Markdown
    view.innerHTML = `<div class="lb-loading"><span class="spin"></span><span>${esc(tt('正在读取…', 'Loading…'))}</span></div>`
    try {
        const { text, truncated } = await loadTextContent(cur)
        if (seq !== lbRenderSeq || !dlg || !dlg.open) return
        let display = text
        if (JSON_EXT.test(cur.name || '') && !truncated && text.trim()) {
            try { display = JSON.stringify(JSON.parse(text), null, 2) } catch { /* keep raw */ }
        }
        lbCurrentText = display
        copyBtn.hidden = false
        const note = truncated
            ? `<div class="lb-note">${esc(tt('仅预览前 512 KB，点击右上角下载查看完整文件。', 'Showing first 512 KB. Download to view the full file.'))}</div>`
            : ''
        if (kind === 'markdown' && !lbRawMode) {
            view.innerHTML = `${note}<div class="lb-md md">${markdown(display)}</div>`
        } else {
            view.innerHTML = `${note}<pre class="lb-code"><code>${highlightCode(display, ext)}</code></pre>`
        }
    } catch (err) {
        if (seq !== lbRenderSeq || !dlg || !dlg.open) return
        view.innerHTML = `<div class="lb-binary">`
            + `<b>${esc(tt('无法预览此文件', 'Could not preview this file'))}</b>`
            + `<small>${esc(String((err && err.message) || err || ''))}</small>`
            + (dlUrl ? `<a class="b lb-bin-dl" href="${esc(dlUrl)}" download="${esc(cur.name || 'file')}" rel="noopener noreferrer">${icon('download', 13)}<span>${esc(tt('下载文件', 'Download file'))}</span></a>` : '')
            + `</div>`
    }
}

function stepLightbox(delta) {
    if (lbItems.length <= 1) return
    lbIndex = (lbIndex + delta + lbItems.length) % lbItems.length
    lbRawMode = false
    paintLightbox()
}

export function openAttachmentPreview(items, index = 0) {
    if (!Array.isArray(items) || !items.length) return
    const dialogEl = ensureLightbox()
    revokeTempUrls()
    lbItems = items
    lbIndex = Math.max(0, Math.min(index, items.length - 1))
    lbRawMode = false
    if (!dialogEl.open) dialogEl.showModal()
    paintLightbox()
}

// Backward-compatible alias for existing image lightbox callers (e.g. contextmenu.js).
export const openLightbox = openAttachmentPreview

export function openLightboxFromButton(btn) {
    if (!btn) return
    const customOpener = typeof btn.closest === 'function' ? btn.closest('.msg-main-wrap')?._tkOpenImage : null
    if (typeof customOpener === 'function' && btn.dataset?.act === 'att-lightbox') {
        customOpener(btn)
        return
    }
    const group = btn.closest('[data-lightbox-group]')
    if (!group) return
    try {
        const items = JSON.parse(group.dataset.lightboxGroup || '[]')
        openAttachmentPreview(items, Number(btn.dataset.idx || 0))
    } catch { /* ignore */ }
}

export function openUrlPreview(rawUrl) {
    if (!rawUrl || typeof document === 'undefined') return
    let safeUrl = ''
    try {
        const u = new URL(String(rawUrl), typeof location !== 'undefined' ? location.href : 'http://localhost/')
        if (u.protocol !== 'http:' && u.protocol !== 'https:') return
        safeUrl = u.href
    } catch { return }

    if (!urlDlg) {
        urlDlg = document.createElement('dialog')
        urlDlg.className = 'att-lightbox lb-url-preview'
        urlDlg.setAttribute('aria-label', tt('内置预览', 'In-app preview'))
        urlDlg.addEventListener('click', (e) => {
            if (e.target === urlDlg || e.target.closest('.lb-close')) { urlDlg.close(); return }
            if (e.target.closest('.lb-url-copy')) {
                const href = urlDlg.dataset.url || ''
                if (href) copy(href, tt('链接已复制', 'Link copied'))
            }
        })
        urlDlg.addEventListener('cancel', (e) => {
            e.preventDefault()
            if (closeMenu(true)) return
            urlDlg.close()
        })
        urlDlg.addEventListener('close', () => {
            const view = urlDlg.querySelector('.lb-view')
            if (view) view.innerHTML = ''
        })
    }
    if (!urlDlg.isConnected) document.body.appendChild(urlDlg)
    urlDlg.dataset.url = safeUrl
    urlDlg.innerHTML = `<div class="lb-frame is-doc">
        <div class="lb-head">
            <span class="lb-title" title="${esc(safeUrl)}">${esc(safeUrl)}</span>
            <button type="button" class="lb-act lb-url-copy">${icon('copy', 13)}<span>${esc(tt('复制链接', 'Copy link'))}</span></button>
            <a class="lb-act lb-url-ext" href="${esc(safeUrl)}" target="_blank" rel="noopener noreferrer">${icon('external', 13)}<span>${esc(tt('在系统浏览器打开', 'Open in system browser'))}</span></a>
            <button type="button" class="pg-ic lb-close" aria-label="${esc(tt('关闭', 'Close'))}">${icon('close', 15)}</button>
        </div>
        <div class="lb-stage">
            <div class="lb-view">
                <iframe class="lb-pdf" sandbox="allow-scripts allow-same-origin allow-forms" referrerpolicy="no-referrer" src="${esc(safeUrl)}" title="${esc(safeUrl)}"></iframe>
            </div>
        </div>
    </div>`
    if (!urlDlg.open) urlDlg.showModal()
}
