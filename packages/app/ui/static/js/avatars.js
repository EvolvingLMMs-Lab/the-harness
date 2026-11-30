// Shared cute Ghost / Soul avatar SVG generator, custom hex color tinting,
// client-side 256x256 PNG crop/upload, and reusable Avatar Picker component.
import { esc, tt } from './i18n.js'
import { sessionKey } from './api.js'

export const GHOST_PRESETS = [
    { id: 'ghost-cyan', label: { zh: '天青', en: 'Cyan' }, body: '#5eead4', shade: '#14b8a6', cheek: '#fb7185' },
    { id: 'ghost-lavender', label: { zh: '丁香紫', en: 'Lavender' }, body: '#c4b5fd', shade: '#8b5cf6', cheek: '#f472b6' },
    { id: 'ghost-peach', label: { zh: '蜜桃', en: 'Peach' }, body: '#fdba74', shade: '#f97316', cheek: '#fb7185' },
    { id: 'ghost-mint', label: { zh: '薄荷', en: 'Mint' }, body: '#86efac', shade: '#22c55e', cheek: '#fb7185' },
    { id: 'ghost-sky', label: { zh: '晴空蓝', en: 'Sky' }, body: '#7dd3fc', shade: '#0ea5e9', cheek: '#f472b6' },
    { id: 'ghost-coral', label: { zh: '珊瑚粉', en: 'Coral' }, body: '#fda4af', shade: '#f43f5e', cheek: '#fb923c' },
    { id: 'ghost-amber', label: { zh: '琥珀', en: 'Amber' }, body: '#fde047', shade: '#eab308', cheek: '#fb7185' },
    { id: 'ghost-moon', label: { zh: '月光银', en: 'Moon' }, body: '#e2e8f0', shade: '#94a3b8', cheek: '#f472b6' },
]

const HEX_RE = /^#[0-9a-fA-F]{6}$/

function hexToRgb(hex) {
    const clean = hex.replace('#', '')
    return [
        parseInt(clean.slice(0, 2), 16),
        parseInt(clean.slice(2, 4), 16),
        parseInt(clean.slice(4, 6), 16),
    ]
}

function rgbToHex(r, g, b) {
    const c = (n) => Math.max(0, Math.min(255, Math.round(n))).toString(16).padStart(2, '0')
    return `#${c(r)}${c(g)}${c(b)}`
}

function mixHex(a, b, ratio) {
    const [r1, g1, b1] = hexToRgb(a), [r2, g2, b2] = hexToRgb(b)
    return rgbToHex(r1 + (r2 - r1) * ratio, g1 + (g2 - g1) * ratio, b1 + (b2 - b1) * ratio)
}

export function resolveGhostColors(preset) {
    const raw = String(preset || '').trim()
    const hit = GHOST_PRESETS.find((p) => p.id === raw)
    if (hit) return { ...hit, hex: hit.body }
    const hex = HEX_RE.test(raw) ? raw.toLowerCase() : (raw.startsWith('ghost-#') && HEX_RE.test(raw.slice(6)) ? raw.slice(6).toLowerCase() : null)
    if (hex) {
        return {
            id: hex,
            body: hex,
            shade: mixHex(hex, '#0f172a', 0.28),
            cheek: '#fb7185',
            hex,
        }
    }
    return { ...GHOST_PRESETS[0], hex: GHOST_PRESETS[0].body }
}

export function defaultPresetForId(id) {
    const s = String(id || 'default')
    let h = 0
    for (let i = 0; i < s.length; i++) h = ((h * 31) + s.charCodeAt(i)) >>> 0
    return GHOST_PRESETS[h % GHOST_PRESETS.length].id
}

// Cute floating little ghost/soul SVG: plump rounded head, scalloped wavy tail,
// bright expressive eyes with tiny shine dots, rosy cheeks, and a soft floating wisp.
export function ghostSvg(preset, size = 26) {
    const c = resolveGhostColors(preset)
    const uid = `gh-${String(c.id).replace(/[^a-z0-9]/gi, '')}-${Math.round(size)}`
    const softBg = `color-mix(in srgb, ${c.body} 18%, var(--ar-raise, #18202c))`
    return `<svg class="gh-svg" width="${size}" height="${size}" viewBox="0 0 40 40" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true" style="background:${softBg};border-radius:inherit">`
        + `<defs><linearGradient id="${uid}" x1="10" y1="6" x2="30" y2="34" gradientUnits="userSpaceOnUse">`
        + `<stop offset="0%" stop-color="${esc(mixHex(c.body, '#ffffff', 0.22))}"/>`
        + `<stop offset="68%" stop-color="${esc(c.body)}"/>`
        + `<stop offset="100%" stop-color="${esc(c.shade)}"/>`
        + `</linearGradient></defs>`
        // subtle floating wisp / halo sparkle
        + `<circle cx="31.5" cy="9.5" r="1.5" fill="${esc(c.body)}" opacity="0.7"/>`
        + `<circle cx="9.2" cy="11" r="1" fill="${esc(c.body)}" opacity="0.55"/>`
        // plump cute ghost silhouette with gentle 3-wave bottom
        + `<path d="M20 7.5C13.4 7.5 9.2 12.2 9.2 19.2V30.1C9.2 31.6 10.9 32.4 12.1 31.5L14.2 29.8C15.1 29.1 16.4 29.1 17.3 29.8L18.5 30.8C19.4 31.5 20.6 31.5 21.5 30.8L22.7 29.8C23.6 29.1 24.9 29.1 25.8 29.8L27.9 31.5C29.1 32.4 30.8 31.6 30.8 30.1V19.2C30.8 12.2 26.6 7.5 20 7.5Z" fill="url(#${uid})"/>`
        // cute glossy eyes
        + `<ellipse cx="16.2" cy="18.6" rx="1.85" ry="2.25" fill="#18202c"/>`
        + `<ellipse cx="23.8" cy="18.6" rx="1.85" ry="2.25" fill="#18202c"/>`
        + `<circle cx="15.55" cy="17.75" r="0.72" fill="#ffffff"/>`
        + `<circle cx="23.15" cy="17.75" r="0.72" fill="#ffffff"/>`
        // rosy cheeks
        + `<ellipse cx="13.2" cy="21.4" rx="1.7" ry="1.05" fill="${esc(c.cheek)}" opacity="0.55"/>`
        + `<ellipse cx="26.8" cy="21.4" rx="1.7" ry="1.05" fill="${esc(c.cheek)}" opacity="0.55"/>`
        // tiny happy smile
        + `<path d="M18.3 21.7C18.9 22.6 21.1 22.6 21.7 21.7" stroke="#18202c" stroke-width="1.35" stroke-linecap="round"/>`
        + `</svg>`
}

export function avatarUrl(identity) {
    if (!identity || !identity.id || !identity.has_avatar) return ''
    const q = new URLSearchParams({ identity: identity.id })
    if (identity.avatar_mtime) q.set('v', String(identity.avatar_mtime))
    const tok = sessionKey()
    if (tok) q.set('token', tok)
    return `/api/app/avatar?${q.toString()}`
}

export function renderAvatarHtml(identity, { size = 26, previewDataUrl = '' } = {}) {
    if (previewDataUrl) {
        return `<img class="gh-img" src="${esc(previewDataUrl)}" width="${size}" height="${size}" alt="">`
    }
    const url = avatarUrl(identity)
    if (url) {
        return `<img class="gh-img" src="${esc(url)}" width="${size}" height="${size}" alt="">`
    }
    const preset = (identity && identity.avatar_preset) || defaultPresetForId(identity && identity.id)
    return ghostSvg(preset, size)
}

// Center-crop any user-selected image (PNG/JPEG/WebP/GIF) onto a 256x256 PNG data URL
// so uploads are crisp, lightweight, and 100% compatible with Character Card V3 PNG export.
export function imageFileToPngDataUrl(file, size = 256) {
    return new Promise((resolve, reject) => {
        if (!file || !String(file.type || '').startsWith('image/')) {
            return reject(new Error(tt('请选择图片文件（PNG / JPG / WebP）', 'Select an image file (PNG, JPG, or WebP)')))
        }
        const reader = new FileReader()
        reader.onerror = () => reject(new Error(tt('无法读取该图片', 'Could not read image file')))
        reader.onload = () => {
            const img = new Image()
            img.onerror = () => reject(new Error(tt('不支持的图片格式', 'Unsupported image format')))
            img.onload = () => {
                const canvas = document.createElement('canvas')
                canvas.width = size
                canvas.height = size
                const ctx = canvas.getContext('2d')
                const side = Math.min(img.naturalWidth || img.width, img.naturalHeight || img.height)
                const sx = Math.max(0, ((img.naturalWidth || img.width) - side) / 2)
                const sy = Math.max(0, ((img.naturalHeight || img.height) - side) / 2)
                ctx.clearRect(0, 0, size, size)
                ctx.drawImage(img, sx, sy, side, side, 0, 0, size, size)
                resolve(canvas.toDataURL('image/png'))
            }
            img.src = String(reader.result || '')
        }
        reader.readAsDataURL(file)
    })
}

export function renderAvatarPickerHtml({ preset = 'ghost-cyan', previewDataUrl = '', existingIdentity = null } = {}) {
    const resolved = resolveGhostColors(preset)
    const isCustomHex = HEX_RE.test(String(preset || '').trim())
    const hasCustomImg = !!(previewDataUrl || (existingIdentity && existingIdentity.has_avatar))
    const previewHtml = renderAvatarHtml(
        previewDataUrl ? null : (hasCustomImg ? existingIdentity : { avatar_preset: preset }),
        { size: 52, previewDataUrl },
    )
    return `<div class="av-pick" data-av-pick>`
        + `<div class="av-prev" data-av-prev>${previewHtml}</div>`
        + `<div class="av-body">`
        + `<div class="av-swatches" role="radiogroup" aria-label="${tt('鬼魂头像颜色', 'Ghost avatar color')}">`
        + GHOST_PRESETS.map((p) => {
            const on = !hasCustomImg && preset === p.id
            return `<button type="button" class="av-dot${on ? ' on' : ''}" data-av-preset="${esc(p.id)}" role="radio" aria-checked="${on}" title="${esc(tt(p.label.zh, p.label.en))}" style="--dot:${esc(p.body)}"></button>`
        }).join('')
        + `<label class="av-dot av-custom${!hasCustomImg && isCustomHex ? ' on' : ''}" title="${tt('自定义颜色', 'Custom color')}" style="--dot:${esc(resolved.hex)}">`
        + `<input type="color" data-av-color value="${esc(resolved.hex)}" aria-label="${tt('自定义颜色', 'Custom color')}">`
        + `<span class="av-plus" aria-hidden="true">+</span></label>`
        + `</div>`
        + `<div class="av-acts">`
        + `<label class="btn quiet av-up"><span>${tt('上传头像', 'Upload image')}</span><input type="file" accept="image/*" data-av-file hidden></label>`
        + `<button type="button" class="btn quiet av-reset" data-av-reset${hasCustomImg ? '' : ' hidden'}>${tt('恢复鬼魂头像', 'Use ghost avatar')}</button>`
        + `</div></div></div>`
}

export function wireAvatarPicker(root, state, { onChange } = {}) {
    const wrap = root.querySelector('[data-av-pick]')
    if (!wrap) return
    const prev = wrap.querySelector('[data-av-prev]')
    const colorInput = wrap.querySelector('[data-av-color]')
    const customLabel = colorInput && colorInput.closest('.av-custom')
    const fileInput = wrap.querySelector('[data-av-file]')
    const resetBtn = wrap.querySelector('[data-av-reset]')

    const refresh = () => {
        const hasImg = !!(state.avatarDataUrl || (state.existingHasAvatar && !state.clearCustomAvatar))
        prev.innerHTML = renderAvatarHtml(
            state.avatarDataUrl ? null : (hasImg ? state.existingIdentity : { avatar_preset: state.avatarPreset }),
            { size: 52, previewDataUrl: state.avatarDataUrl || '' },
        )
        const isHex = HEX_RE.test(String(state.avatarPreset || ''))
        wrap.querySelectorAll('[data-av-preset]').forEach((b) => {
            const on = !hasImg && b.dataset.avPreset === state.avatarPreset
            b.classList.toggle('on', on)
            b.setAttribute('aria-checked', on ? 'true' : 'false')
        })
        if (customLabel) {
            const c = resolveGhostColors(state.avatarPreset)
            customLabel.classList.toggle('on', !hasImg && isHex)
            customLabel.style.setProperty('--dot', c.hex)
            if (colorInput && colorInput.value.toLowerCase() !== c.hex.toLowerCase()) colorInput.value = c.hex
        }
        if (resetBtn) resetBtn.hidden = !hasImg
    }

    wrap.querySelectorAll('[data-av-preset]').forEach((b) => {
        b.onclick = () => {
            state.avatarPreset = b.dataset.avPreset
            state.avatarDataUrl = ''
            state.clearCustomAvatar = true
            refresh()
            if (onChange) onChange(state)
        }
    })
    if (colorInput) {
        const applyColor = () => {
            state.avatarPreset = colorInput.value.toLowerCase()
            state.avatarDataUrl = ''
            state.clearCustomAvatar = true
            refresh()
            if (onChange) onChange(state)
        }
        colorInput.oninput = applyColor
        colorInput.onchange = applyColor
    }
    if (fileInput) {
        fileInput.onchange = async () => {
            const file = fileInput.files && fileInput.files[0]
            fileInput.value = ''
            if (!file) return
            try {
                state.avatarDataUrl = await imageFileToPngDataUrl(file, 256)
                state.clearCustomAvatar = false
                refresh()
                if (onChange) onChange(state)
            } catch (err) {
                if (onChange) onChange(state, err)
            }
        }
    }
    if (resetBtn) {
        resetBtn.onclick = () => {
            state.avatarDataUrl = ''
            state.clearCustomAvatar = true
            refresh()
            if (onChange) onChange(state)
        }
    }
    refresh()
}
