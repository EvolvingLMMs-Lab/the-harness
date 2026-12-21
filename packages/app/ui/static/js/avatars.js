// Unified Bean-Eyed Modular SVG Avatar System (Notion Faces + Picrew layered Z-order),
// legacy Ghost SVG compatibility, 256x256 PNG upload/crop, PNG rasterizer for Character Card V3,
// built-in bean-eyed AI style-transfer prompt helper, and shared Agent/Owner Avatar Picker.
import { esc, tt } from './i18n.js'
import { sessionKey } from './api.js'

export const AVATAR_FALLBACK_TIERS = ['bound_asset', 'procedural_iris', 'monogram', 'neutral_shell']
export const IRIS_PACK_LOOK_BASE = 'packs/iris-studio-v1/look'
export const IRIS_LOOK_MODULES = Object.freeze(['atlas.mjs', 'field.mjs', 'paint.mjs', 'portrait.mjs', 'seeds.mjs'])
export const IRIS_RUNTIME_ASSET = 'runtime/iris_projection_runtime.mjs'

export const NEUTRAL_PRESETS = [
    { id: 'shell-slate', label: { zh: '雾岩默认', en: 'Slate Shell' }, bg: '#334155', fg: '#cbd5e1', body: '#64748b' },
    { id: 'shell-mist', label: { zh: '雾蓝默认', en: 'Mist Shell' }, bg: '#2e4054', fg: '#c8d9e8', body: '#5b7c99' },
    { id: 'shell-sage', label: { zh: '鼠尾草默认', en: 'Sage Shell' }, bg: '#2d443d', fg: '#c8ddd5', body: '#5d8274' },
    { id: 'shell-sand', label: { zh: '暖砂默认', en: 'Sand Shell' }, bg: '#473f38', fg: '#ddd3c7', body: '#8c7b6b' },
    { id: 'shell-dusk', label: { zh: '烟紫默认', en: 'Dusk Shell' }, bg: '#3c374b', fg: '#d4cee4', body: '#766d8c' },
    { id: 'shell-clay', label: { zh: '陶灰默认', en: 'Clay Shell' }, bg: '#4a3837', fg: '#e2cecd', body: '#8f6d6a' },
    { id: 'shell-owner', label: { zh: '无形象默认', en: 'Neutral Default' }, bg: '#2b2f38', fg: '#cfd5df', body: '#717684' },
]

export const BEAN_BACKGROUNDS = [
    { id: 0, hex: '#1e2028', glow: '#363b4d', label: { zh: '暗影黑', en: 'Studio Dark' } },
    { id: 1, hex: '#161b2a', glow: '#2b395c', label: { zh: '夜航蓝', en: 'Midnight' } },
    { id: 2, hex: '#f5efe6', glow: '#ffffff', label: { zh: '燕麦白', en: 'Oat Cream' } },
    { id: 3, hex: '#dbeafe', glow: '#eff6ff', label: { zh: '晴空蓝', en: 'Sky Mist' } },
    { id: 4, hex: '#dcfce7', glow: '#f0fdf4', label: { zh: '薄荷绿', en: 'Mint Soft' } },
    { id: 5, hex: '#fce7f3', glow: '#fdf2f8', label: { zh: '樱花粉', en: 'Sakura' } },
    { id: 6, hex: '#ede9fe', glow: '#f5f3ff', label: { zh: '丁香紫', en: 'Lavender' } },
    { id: 7, hex: '#fef3c7', glow: '#fffbeb', label: { zh: '奶油黄', en: 'Butter' } },
    { id: 8, hex: '#2f3a4a', glow: '#475569', label: { zh: '石板灰', en: 'Slate' } },
    { id: 9, hex: '#133c3b', glow: '#1f5d5b', label: { zh: '深林青', en: 'Deep Teal' } },
]

export const BEAN_SKINS = [
    { id: 0, fill: '#fce5d4', shadow: '#efc6aa', blush: '#f4979c', label: { zh: '瓷白', en: 'Porcelain' } },
    { id: 1, fill: '#f8d7be', shadow: '#e4b390', blush: '#f08e8d', label: { zh: '暖象牙', en: 'Warm Ivory' } },
    { id: 2, fill: '#eec09a', shadow: '#d49d72', blush: '#e6847c', label: { zh: '蜜桃麦', en: 'Honey' } },
    { id: 3, fill: '#d69c72', shadow: '#b97c52', blush: '#d6746e', label: { zh: '焦糖', en: 'Caramel' } },
    { id: 4, fill: '#a9704c', shadow: '#895636', blush: '#c46460', label: { zh: '古铜', en: 'Bronze' } },
    { id: 5, fill: '#7a4d35', shadow: '#5e3925', blush: '#a8514e', label: { zh: '深棕', en: 'Espresso' } },
]

export const BEAN_HAIR_COLORS = [
    { id: 0, main: '#2a2b34', dark: '#1c1d24', hi: '#464857', label: { zh: '碳黑', en: 'Charcoal' } },
    { id: 1, main: '#5b3c2c', dark: '#3f281c', hi: '#7c5540', label: { zh: '栗棕', en: 'Chestnut' } },
    { id: 2, main: '#6b2232', dark: '#4c1622', hi: '#913549', label: { zh: '绯酒红', en: 'Crimson' } },
    { id: 3, main: '#24345c', dark: '#17223e', hi: '#3a5187', label: { zh: '墨海蓝', en: 'Indigo' } },
    { id: 4, main: '#2596ad', dark: '#186c7d', hi: '#4ec2d9', label: { zh: '霓虹青', en: 'Neon Cyan' } },
    { id: 5, main: '#9dcaf2', dark: '#72a4d4', hi: '#c7e2fa', label: { zh: '冰川蓝', en: 'Ice Blue' } },
    { id: 6, main: '#f29eb6', dark: '#d67391', hi: '#f9c2d2', label: { zh: '樱花粉', en: 'Sakura' } },
    { id: 7, main: '#42a67a', dark: '#2d7d59', hi: '#6fc79f', label: { zh: '薄荷绿', en: 'Mint' } },
    { id: 8, main: '#e2e6f0', dark: '#bfc6d9', hi: '#f6f8fc', label: { zh: '银霜白', en: 'Silver' } },
    { id: 9, main: '#7a5cc7', dark: '#593e9e', hi: '#9e82e3', label: { zh: '星云紫', en: 'Violet' } },
    { id: 10, main: '#f0b865', dark: '#ce923d', hi: '#f8d499', label: { zh: '暖金', en: 'Honey Gold' } },
]

export const BEAN_EXPRESSIONS = [
    { id: 0, label: { zh: '经典豆豆', en: 'Classic' } },
    { id: 1, label: { zh: '开心微笑', en: 'Happy' } },
    { id: 2, label: { zh: '星星眼', en: 'Sparkle' } },
    { id: 3, label: { zh: '困困眯眼', en: 'Sleepy' } },
    { id: 4, label: { zh: '俏皮眨眼', en: 'Wink' } },
    { id: 5, label: { zh: '弯弯笑眼', en: 'Joy' } },
]

export const BEAN_HAIRSTYLES = [
    { id: 0, label: { zh: '齐刘海短发', en: 'Bob' } },
    { id: 1, label: { zh: '蓬松碎短发', en: 'Fluffy' } },
    { id: 2, label: { zh: '柔顺中长发', en: 'Layered' } },
    { id: 3, label: { zh: '侧分狼尾', en: 'Side Swept' } },
    { id: 4, label: { zh: '长波浪卷', en: 'Long Waves' } },
    { id: 5, label: { zh: '刺猬凌乱', en: 'Spiky' } },
    { id: 6, label: { zh: '元气双马尾', en: 'Twin Tails' } },
    { id: 7, label: { zh: '蓬松小卷毛', en: 'Curly' } },
    { id: 8, label: { zh: '高丸子头', en: 'High Bun' } },
]

export const BEAN_ACCESSORIES = [
    { id: 0, label: { zh: '无', en: 'None' } },
    { id: 1, label: { zh: '猫耳', en: 'Cat Ears' } },
    { id: 2, label: { zh: '白狐帽', en: 'Fox Cap' } },
    { id: 3, label: { zh: '耳机', en: 'Headphones' } },
    { id: 4, label: { zh: '蝴蝶结', en: 'Ribbon' } },
    { id: 5, label: { zh: '毛线帽', en: 'Beanie' } },
    { id: 6, label: { zh: '小嫩芽', en: 'Sprout' } },
    { id: 7, label: { zh: '星形发夹', en: 'Star Pin' } },
]

export const BEAN_GLASSES = [
    { id: 0, label: { zh: '无', en: 'None' } },
    { id: 1, label: { zh: '圆框眼镜', en: 'Round' } },
    { id: 2, label: { zh: '方框眼镜', en: 'Square' } },
    { id: 3, label: { zh: '酷墨镜', en: 'Shades' } },
]

export const BEAN_OUTFITS = [
    { id: 0, label: { zh: '简约卫衣', en: 'Crewneck' } },
    { id: 1, label: { zh: '连帽衫', en: 'Hoodie' } },
    { id: 2, label: { zh: '水手领', en: 'Sailor' } },
    { id: 3, label: { zh: '暖围巾', en: 'Scarf' } },
    { id: 4, label: { zh: '立领外套', en: 'Jacket' } },
    { id: 5, label: { zh: '高领针织', en: 'Turtleneck' } },
]

export const BEAN_PRESETS = [
    { id: 'bean-neon', label: { zh: '霓虹电波', en: 'Neon' }, body: '#06b6d4', recipe: 'bean:b0s0e0h1c4a3g0o1' },
    { id: 'bean-fox', label: { zh: '白狐帽', en: 'Fox' }, body: '#f97316', recipe: 'bean:b0s0e0h2c8a2g0o2' },
    { id: 'bean-neko', label: { zh: '黑猫耳', en: 'Neko' }, body: '#ec4899', recipe: 'bean:b0s0e1h0c0a1g0o0' },
    { id: 'bean-sky', label: { zh: '水手蓝', en: 'Sky' }, body: '#38bdf8', recipe: 'bean:b0s0e0h3c5a4g0o2' },
    { id: 'bean-crimson', label: { zh: '绯红长发', en: 'Crimson' }, body: '#be123c', recipe: 'bean:b0s1e0h4c2a0g0o0' },
    { id: 'bean-indigo', label: { zh: '墨蓝卷毛', en: 'Indigo' }, body: '#4f46e5', recipe: 'bean:b0s1e0h5c3a0g0o4' },
    { id: 'bean-mint', label: { zh: '薄荷发芽', en: 'Mint' }, body: '#10b981', recipe: 'bean:b4s0e1h2c7a6g0o1' },
    { id: 'bean-sakura', label: { zh: '樱粉双马尾', en: 'Sakura' }, body: '#f472b6', recipe: 'bean:b5s0e2h6c6a1g0o2' },
    { id: 'bean-sun', label: { zh: '暖阳卷发', en: 'Sun' }, body: '#f59e0b', recipe: 'bean:b7s2e1h7c1a0g1o3' },
    { id: 'bean-plum', label: { zh: '紫罗兰眼镜', en: 'Plum' }, body: '#8b5cf6', recipe: 'bean:b6s0e0h4c9a0g1o5' },
    { id: 'bean-cobalt', label: { zh: '星海耳机', en: 'Cobalt' }, body: '#2563eb', recipe: 'bean:b1s1e4h1c3a3g0o1' },
    { id: 'bean-matcha', label: { zh: '抹茶毛线帽', en: 'Matcha' }, body: '#16a34a', recipe: 'bean:b2s1e3h0c1a5g0o3' },
    { id: 'bean-amber', label: { zh: '焦糖墨镜', en: 'Amber' }, body: '#d97706', recipe: 'bean:b8s2e0h5c2a0g3o4' },
    { id: 'bean-slate', label: { zh: '银霜星卡', en: 'Slate' }, body: '#94a3b8', recipe: 'bean:b1s0e2h3c8a7g0o5' },
    { id: 'bean-peach', label: { zh: '蜜桃丸子头', en: 'Peach' }, body: '#fb7185', recipe: 'bean:b2s1e1h8c6a4g0o3' },
    { id: 'bean-owner', label: { zh: '经典主人', en: 'Owner' }, body: '#334155', recipe: 'bean:b0s1e0h1c0a0g1o1' },
]

export const GHOST_PRESETS = [
    { id: 'ghost-cyan', label: { zh: '霓虹青', en: 'Cyan' }, body: '#06b6d4' },
    { id: 'ghost-lavender', label: { zh: '紫罗兰', en: 'Lavender' }, body: '#8b5cf6' },
    { id: 'ghost-peach', label: { zh: '琥珀橙', en: 'Orange' }, body: '#f97316' },
    { id: 'ghost-mint', label: { zh: '电波绿', en: 'Mint' }, body: '#10b981' },
    { id: 'ghost-sky', label: { zh: '天青蓝', en: 'Sky' }, body: '#38bdf8' },
    { id: 'ghost-coral', label: { zh: '珊瑚红', en: 'Coral' }, body: '#f43f5e' },
    { id: 'ghost-amber', label: { zh: '警戒黄', en: 'Amber' }, body: '#eab308' },
    { id: 'ghost-moon', label: { zh: '钛灰', en: 'Slate' }, body: '#94a3b8' },
]

export const BEAN_AI_STYLE_PROMPT =
    'Transform the character or portrait in the attached reference image into a minimalist flat lineless chibi icon portrait: '
    + 'square 1:1 crop, dark matte charcoal background (#1e2028), head slightly tilted gently (~6 degrees) peeking from the lower edge with minimal collar/shoulders, '
    + 'pure flat vector color blocks with zero black outlines, soft warm skin shading, two simple vertical dark espresso pill-shaped bean eyes, '
    + 'soft coral-pink oval cheek blushes, no nose and no mouth (or a tiny subtle curve), preserving the subject\'s iconic hairstyle, hair color, ears, hat, glasses, or accessories in simplified clean shapes.'

const HEX_RE = /^#[0-9a-fA-F]{6}$/
const BEAN_RECIPE_RE = /^bean:b(\d+)s(\d+)e(\d+)h(\d+)c(\d+)a(\d+)g(\d+)o(\d+)$/
const GENOME_SUFFIX_RE = /@(?:[0-9a-fA-F]{64}|[0-9]{1,6})$/

export function stripAvatarGenome(value) {
    return String(value || '').trim().replace(GENOME_SUFFIX_RE, '')
}

const clampIdx = (n, arr) => {
    const v = Number(n)
    if (!Number.isFinite(v) || v < 0) return 0
    return Math.floor(v) % arr.length
}

export function encodeBeanRecipe(r = {}) {
    return `bean:b${clampIdx(r.bg, BEAN_BACKGROUNDS)}`
        + `s${clampIdx(r.skin, BEAN_SKINS)}`
        + `e${clampIdx(r.expr, BEAN_EXPRESSIONS)}`
        + `h${clampIdx(r.hair, BEAN_HAIRSTYLES)}`
        + `c${clampIdx(r.hairColor, BEAN_HAIR_COLORS)}`
        + `a${clampIdx(r.acc, BEAN_ACCESSORIES)}`
        + `g${clampIdx(r.glasses, BEAN_GLASSES)}`
        + `o${clampIdx(r.outfit, BEAN_OUTFITS)}`
}

export function decodeBeanRecipe(value) {
    const raw = stripAvatarGenome(value)
    const presetHit = BEAN_PRESETS.find((p) => p.id === raw)
    const str = presetHit ? presetHit.recipe : raw
    const m = BEAN_RECIPE_RE.exec(str)
    if (!m) return null
    return {
        bg: clampIdx(m[1], BEAN_BACKGROUNDS),
        skin: clampIdx(m[2], BEAN_SKINS),
        expr: clampIdx(m[3], BEAN_EXPRESSIONS),
        hair: clampIdx(m[4], BEAN_HAIRSTYLES),
        hairColor: clampIdx(m[5], BEAN_HAIR_COLORS),
        acc: clampIdx(m[6], BEAN_ACCESSORIES),
        glasses: clampIdx(m[7], BEAN_GLASSES),
        outfit: clampIdx(m[8], BEAN_OUTFITS),
    }
}

export function isBeanPreset(value) {
    return decodeBeanRecipe(value) !== null
}

export function isNeutralPreset(value) {
    const raw = String(value || '').trim()
    return NEUTRAL_PRESETS.some((p) => p.id === raw)
}

export function resolveNeutralPreset(value) {
    const raw = String(value || '').trim()
    return NEUTRAL_PRESETS.find((p) => p.id === raw) || NEUTRAL_PRESETS[0]
}

export function neutralShellSvg(preset, size = 26) {
    const c = resolveNeutralPreset(preset)
    // Minimal Google-style faceless head-and-shoulders silhouette inside the unified 1:1 rounded frame.
    // Zero eyes, mouth, hair, or gender assumptions; Astra will polish the exact curve language.
    return `<svg class="gh-svg shell-svg" width="${size}" height="${size}" viewBox="0 0 120 120" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">`
        + `<rect width="120" height="120" rx="22" fill="${esc(c.bg)}"/>`
        + `<path d="M60 28 C44 28 34 38.5 34 53 C34 67.5 44 78 60 78 C76 78 86 67.5 86 53 C86 38.5 76 28 60 28 Z" fill="${esc(c.fg)}" opacity="0.9"/>`
        + `<path d="M22 120 C24 96 40 85 60 85 C80 85 96 96 98 120 Z" fill="${esc(c.fg)}" opacity="0.82"/>`
        + `</svg>`
}

export function randomBeanRecipe() {
    const pick = (arr) => Math.floor(Math.random() * arr.length)
    // Bias slightly toward studio dark/soft backgrounds and tasteful accessories
    const bg = Math.random() < 0.45 ? pick(BEAN_BACKGROUNDS.slice(0, 2)) : pick(BEAN_BACKGROUNDS)
    const acc = Math.random() < 0.35 ? 0 : pick(BEAN_ACCESSORIES)
    const glasses = Math.random() < 0.72 ? 0 : pick(BEAN_GLASSES)
    return encodeBeanRecipe({
        bg,
        skin: pick(BEAN_SKINS.slice(0, 4)),
        expr: pick(BEAN_EXPRESSIONS),
        hair: pick(BEAN_HAIRSTYLES),
        hairColor: pick(BEAN_HAIR_COLORS),
        acc,
        glasses,
        outfit: pick(BEAN_OUTFITS),
    })
}

export function resolveGhostColors(preset) {
    const raw = stripAvatarGenome(preset)
    const neutralHit = NEUTRAL_PRESETS.find((p) => p.id === raw)
    if (neutralHit) return { ...neutralHit, hex: neutralHit.body }
    const beanHit = BEAN_PRESETS.find((p) => p.id === raw)
    if (beanHit) return { ...beanHit, hex: beanHit.body }
    const hit = GHOST_PRESETS.find((p) => p.id === raw)
    if (hit) return { ...hit, hex: hit.body }
    const hex = HEX_RE.test(raw) ? raw.toLowerCase() : (raw.startsWith('ghost-#') && HEX_RE.test(raw.slice(6)) ? raw.slice(6).toLowerCase() : null)
    if (hex) {
        return { id: hex, body: hex, hex }
    }
    return { ...GHOST_PRESETS[0], hex: GHOST_PRESETS[0].body }
}

const NEUTRAL_AGENT_POOL = NEUTRAL_PRESETS.filter((p) => p.id !== 'shell-owner')

export function defaultPresetForId(id) {
    const s = String(id || 'default').trim()
    if (s === '_owner' || s === 'owner') return 'shell-owner'
    let h = 0
    for (let i = 0; i < s.length; i++) h = ((h * 31) + s.charCodeAt(i)) >>> 0
    return NEUTRAL_AGENT_POOL[h % NEUTRAL_AGENT_POOL.length].id
}

function renderHairBack(styleId, c) {
    switch (styleId) {
        case 0: // Bob
            return `<path d="M22 58 C20 30 38 17 60 17 C82 17 100 30 98 58 L100 92 C93 96 86 96 82 91 L38 91 C34 96 27 96 20 92 Z" fill="${c.dark}"/>`
        case 1: // Fluffy short
            return `<path d="M23 56 C20 32 36 16 60 16 C84 16 100 32 97 56 C99 66 94 76 88 80 L32 80 C26 76 21 66 23 56 Z" fill="${c.dark}"/>`
        case 2: // Soft layered shoulder
            return `<path d="M21 56 C19 28 38 15 60 15 C82 15 101 28 99 56 C103 74 102 96 95 108 L25 108 C18 96 17 74 21 56 Z" fill="${c.dark}"/>`
        case 3: // Side-swept wolf
            return `<path d="M21 56 C20 27 38 15 60 15 C82 15 100 28 98 58 L104 88 C98 94 90 95 85 90 L34 94 C26 96 20 90 18 82 Z" fill="${c.dark}"/>`
        case 4: // Long flowing waves
            return `<path d="M20 52 C18 24 38 14 60 14 C82 14 102 24 100 52 C106 72 108 98 102 122 L18 122 C12 98 14 72 20 52 Z" fill="${c.dark}"/>`
                + `<path d="M16 74 C12 88 15 106 24 116 C32 104 30 88 26 74 Z M104 74 C108 88 105 106 96 116 C88 104 90 88 94 74 Z" fill="${c.main}"/>`
        case 5: // Spiky / messy curls
            return `<path d="M17 62 L23 44 L15 36 L29 29 L32 15 L48 21 L60 10 L73 20 L89 15 L91 29 L105 36 L97 47 L103 63 L93 74 L27 74 Z" fill="${c.dark}"/>`
        case 6: // Twin tails
            return `<path d="M23 56 C21 28 39 16 60 16 C81 16 99 28 97 56 L92 84 L28 84 Z" fill="${c.dark}"/>`
                + `<path d="M24 44 C10 48 6 72 10 98 C16 104 24 98 25 84 C26 70 28 56 29 48 Z" fill="${c.main}"/>`
                + `<path d="M96 44 C110 48 114 72 110 98 C104 104 96 98 95 84 C94 70 92 56 91 48 Z" fill="${c.main}"/>`
                + `<circle cx="24" cy="48" r="4.5" fill="#f472b6"/><circle cx="96" cy="48" r="4.5" fill="#f472b6"/>`
        case 7: // Puffy curly cloud
            return `<g fill="${c.dark}">`
                + `<circle cx="26" cy="48" r="16"/><circle cx="94" cy="48" r="16"/>`
                + `<circle cx="34" cy="30" r="16"/><circle cx="86" cy="30" r="16"/>`
                + `<circle cx="60" cy="24" r="18"/><circle cx="24" cy="68" r="13"/><circle cx="96" cy="68" r="13"/>`
                + `</g>`
        case 8: // High bun
            return `<circle cx="60" cy="14" r="15" fill="${c.main}"/>`
                + `<ellipse cx="60" cy="24" rx="14" ry="4.5" fill="${c.dark}"/>`
                + `<path d="M23 56 C21 30 39 18 60 18 C81 18 99 30 97 56 L92 84 L28 84 Z" fill="${c.dark}"/>`
        default:
            return ''
    }
}

function renderOutfit(styleId, hairColor) {
    const accent = hairColor.main
    const dark = '#242731'
    switch (styleId) {
        case 0: // Minimal crewneck
            return `<path d="M24 126 C26 102 40 94 60 94 C80 94 94 102 96 126 Z" fill="${dark}"/>`
                + `<path d="M46 95 Q60 105 74 95" fill="none" stroke="${accent}" stroke-width="3.5" stroke-linecap="round"/>`
        case 1: // Cozy hoodie
            return `<path d="M22 126 C24 100 38 93 60 93 C82 93 96 100 98 126 Z" fill="${accent}"/>`
                + `<path d="M38 96 Q60 112 82 96 L76 118 L44 118 Z" fill="rgba(0,0,0,0.16)"/>`
                + `<line x1="51" y1="104" x2="50" y2="120" stroke="#ffffff" stroke-width="2.4" stroke-linecap="round" opacity="0.85"/>`
                + `<line x1="69" y1="104" x2="70" y2="120" stroke="#ffffff" stroke-width="2.4" stroke-linecap="round" opacity="0.85"/>`
        case 2: // Sailor collar
            return `<path d="M24 126 C26 101 40 94 60 94 C80 94 94 101 96 126 Z" fill="#f8fafc"/>`
                + `<path d="M34 97 L60 115 L86 97 L78 122 L60 113 L42 122 Z" fill="#253555"/>`
                + `<path d="M54 110 L60 115 L66 110 L63 121 L57 121 Z" fill="#e11d48"/>`
        case 3: // Warm scarf
            return `<path d="M24 126 C26 102 40 94 60 94 C80 94 94 102 96 126 Z" fill="#3a3f4e"/>`
                + `<rect x="33" y="91" width="54" height="15" rx="7.5" fill="${accent}"/>`
                + `<rect x="65" y="101" width="13" height="22" rx="5" fill="${hairColor.dark}"/>`
        case 4: // Jacket + shirt collar
            return `<path d="M22 126 C25 100 39 94 60 94 C81 94 95 100 98 126 Z" fill="#1e222d"/>`
                + `<path d="M48 94 L60 114 L72 94 Z" fill="#eef2f6"/>`
                + `<path d="M40 95 L53 118 L44 122 L33 102 Z M80 95 L67 118 L76 122 L87 102 Z" fill="${accent}"/>`
        case 5: // Turtleneck
            return `<path d="M24 126 C26 102 40 94 60 94 C80 94 94 102 96 126 Z" fill="${hairColor.dark}"/>`
                + `<rect x="44" y="88" width="32" height="14" rx="6" fill="${accent}"/>`
        default:
            return ''
    }
}

function renderExpression(exprId, skin) {
    // Frozen bean-eye rule (03:41 / 04:06): clean flat classic ellipses/capsules only —
    // zero mouth, zero white highlight dots, and zero rare pupil outlines inside bean eyes.
    const ink = '#1e1716'
    const blush = `<ellipse cx="36" cy="74" rx="6.6" ry="3.7" fill="${skin.blush}" opacity="0.52"/>`
        + `<ellipse cx="84" cy="74" rx="6.6" ry="3.7" fill="${skin.blush}" opacity="0.52"/>`
    switch (exprId) {
        case 0: // Classic vertical flat bean ellipses
            return blush
                + `<ellipse cx="45.7" cy="61.8" rx="3.4" ry="7.6" fill="${ink}"/>`
                + `<ellipse cx="74.3" cy="61.8" rx="3.4" ry="7.6" fill="${ink}"/>`
        case 1: // Soft tall flat bean ellipses
            return blush
                + `<ellipse cx="45.5" cy="61.2" rx="3.2" ry="8.1" fill="${ink}"/>`
                + `<ellipse cx="74.5" cy="61.2" rx="3.2" ry="8.1" fill="${ink}"/>`
        case 2: // Full round flat bean ovals (zero white highlight dots)
            return blush
                + `<ellipse cx="45.7" cy="61.8" rx="4.1" ry="7.4" fill="${ink}"/>`
                + `<ellipse cx="74.3" cy="61.8" rx="4.1" ry="7.4" fill="${ink}"/>`
        case 3: // Sleepy flat horizontal bean bars
            return blush
                + `<rect x="40" y="60.5" width="11" height="4.2" rx="2.1" fill="${ink}"/>`
                + `<rect x="69" y="60.5" width="11" height="4.2" rx="2.1" fill="${ink}"/>`
        case 4: // Playful wink (one flat bean ellipse + one clean arc, zero mouth)
            return blush
                + `<ellipse cx="45.7" cy="61.8" rx="3.4" ry="7.6" fill="${ink}"/>`
                + `<path d="M69 62 Q74.5 56 80 62" fill="none" stroke="${ink}" stroke-width="3.2" stroke-linecap="round"/>`
        case 5: // Joyful crescent arcs (zero mouth)
            return blush
                + `<path d="M40 63 Q45.7 55 51.4 63" fill="none" stroke="${ink}" stroke-width="3.4" stroke-linecap="round"/>`
                + `<path d="M68.6 63 Q74.3 55 80 63" fill="none" stroke="${ink}" stroke-width="3.4" stroke-linecap="round"/>`
        default:
            return blush
                + `<ellipse cx="45.7" cy="61.8" rx="3.4" ry="7.6" fill="${ink}"/>`
                + `<ellipse cx="74.3" cy="61.8" rx="3.4" ry="7.6" fill="${ink}"/>`
    }
}

function renderHairFront(styleId, c) {
    const shadow = 'rgba(0,0,0,0.07)'
    switch (styleId) {
        case 0: // Clean bob bangs
            return `<path d="M24 54 C24 27 40 18 60 18 C80 18 96 27 96 54 L94 74 C90 66 89 56 88 47 L77 50 L75 43 L64 49 L58 42 L48 50 L43 43 L32 48 C31 56 30 66 26 74 Z" fill="${c.main}"/>`
                + `<path d="M36 32 Q60 24 84 32" fill="none" stroke="${c.hi}" stroke-width="3.2" stroke-linecap="round" opacity="0.42"/>`
        case 1: // Fluffy layered short
            return `<path d="M24 55 C23 26 39 17 60 17 C81 17 97 26 96 55 C92 50 90 44 88 41 L82 52 L75 40 L64 52 L55 39 L44 51 L38 41 L31 52 C29 47 27 50 24 55 Z" fill="${c.main}"/>`
                + `<path d="M38 30 Q60 22 82 30" fill="none" stroke="${c.hi}" stroke-width="3" stroke-linecap="round" opacity="0.45"/>`
        case 2: // Soft parted bangs
            return `<path d="M23 58 C23 26 40 16 60 16 C80 16 97 26 97 58 L95 82 C90 73 89 58 88 45 C80 49 71 48 62 39 C54 49 43 50 32 46 C31 58 30 73 25 82 Z" fill="${c.main}"/>`
                + `<path d="M35 33 Q52 25 60 31 Q69 25 85 33" fill="none" stroke="${c.hi}" stroke-width="2.8" stroke-linecap="round" opacity="0.42"/>`
        case 3: // Side-swept anime bangs
            return `<path d="M23 56 C23 26 40 16 60 16 C80 16 97 26 97 56 L94 74 C90 66 89 54 88 44 C76 51 56 54 34 45 C31 54 30 66 26 74 Z" fill="${c.main}"/>`
                + `<path d="M40 34 Q63 26 86 35" fill="none" stroke="${c.hi}" stroke-width="3" stroke-linecap="round" opacity="0.4"/>`
        case 4: // Long waves framing cheeks
            return `<path d="M22 56 C22 25 39 16 60 16 C81 16 98 25 98 56 C98 76 96 92 89 102 C85 88 87 62 86 44 C75 49 66 47 60 37 C54 47 45 49 34 44 C33 62 35 88 31 102 C24 92 22 76 22 56 Z" fill="${c.main}"/>`
                + `<path d="M36 31 Q60 22 84 31" fill="none" stroke="${c.hi}" stroke-width="3.2" stroke-linecap="round" opacity="0.4"/>`
        case 5: // Spiky energetic front
            return `<path d="M22 54 C21 28 38 17 60 17 C82 17 99 28 98 54 L91 44 L86 55 L76 41 L66 56 L58 38 L47 54 L39 40 L31 53 Z" fill="${c.main}"/>`
                + `<path d="M46 21 L54 12 L61 20 L69 11 L74 22" fill="${c.main}"/>`
        case 6: // Twin tails wispy bangs
            return `<path d="M24 54 C24 27 40 17 60 17 C80 17 96 27 96 54 L92 70 C89 62 89 52 87 44 L78 51 L71 42 L61 52 L53 41 L43 51 L34 44 C31 52 31 62 28 70 Z" fill="${c.main}"/>`
                + `<path d="M36 32 Q60 24 84 32" fill="none" stroke="${c.hi}" stroke-width="3" stroke-linecap="round" opacity="0.45"/>`
        case 7: // Curly bangs
            return `<g fill="${c.main}">`
                + `<circle cx="34" cy="36" r="12"/><circle cx="48" cy="30" r="13"/><circle cx="64" cy="29" r="13"/>`
                + `<circle cx="79" cy="33" r="12"/><circle cx="88" cy="44" r="10"/><circle cx="31" cy="46" r="10"/>`
                + `</g><path d="M34 39 Q60 32 86 39" fill="none" stroke="${shadow}" stroke-width="2" opacity="0.4"/>`
        case 8: // High bun clean bangs
            return `<path d="M24 54 C24 28 40 19 60 19 C80 19 96 28 96 54 L92 68 C89 60 88 50 86 43 C74 47 46 47 34 43 C32 50 31 60 28 68 Z" fill="${c.main}"/>`
                + `<path d="M40 31 Q60 24 80 31" fill="none" stroke="${c.hi}" stroke-width="2.8" stroke-linecap="round" opacity="0.45"/>`
        default:
            return ''
    }
}

function renderGlasses(id) {
    switch (id) {
        case 1: // Thin round glasses
            return `<g fill="none" stroke="#313647" stroke-width="2.2">`
                + `<circle cx="45.7" cy="61.5" r="11.2" fill="rgba(255,255,255,0.08)"/>`
                + `<circle cx="74.3" cy="61.5" r="11.2" fill="rgba(255,255,255,0.08)"/>`
                + `<path d="M56.9 61.5 Q60 59.5 63.1 61.5"/>`
                + `<line x1="27" y1="60" x2="34.5" y2="61"/><line x1="85.5" y1="61" x2="93" y2="60"/>`
                + `</g>`
        case 2: // Sleek rectangular frames
            return `<g fill="none" stroke="#1e222e" stroke-width="2.4" stroke-linejoin="round">`
                + `<rect x="34" y="53" width="23" height="16.5" rx="4" fill="rgba(255,255,255,0.08)"/>`
                + `<rect x="63" y="53" width="23" height="16.5" rx="4" fill="rgba(255,255,255,0.08)"/>`
                + `<line x1="57" y1="60" x2="63" y2="60"/>`
                + `</g>`
        case 3: // Cool shades
            return `<g>`
                + `<rect x="33.5" y="52.5" width="24" height="17" rx="5.5" fill="#181a22"/>`
                + `<rect x="62.5" y="52.5" width="24" height="17" rx="5.5" fill="#181a22"/>`
                + `<rect x="55" y="57.5" width="10" height="3.2" rx="1.5" fill="#181a22"/>`
                + `<line x1="38" y1="57" x2="46" y2="57" stroke="#ffffff" stroke-width="2" stroke-linecap="round" opacity="0.28"/>`
                + `<line x1="67" y1="57" x2="75" y2="57" stroke="#ffffff" stroke-width="2" stroke-linecap="round" opacity="0.28"/>`
                + `</g>`
        default:
            return ''
    }
}

function renderAccessory(accId, hairColor) {
    switch (accId) {
        case 1: // Plush cat ears (color-linked to hair!)
            return `<g>`
                + `<path d="M27 36 L24 12 L46 24 Z" fill="${hairColor.main}"/>`
                + `<path d="M30 33 L28 18 L41 25 Z" fill="#f6a5b5"/>`
                + `<path d="M93 36 L96 12 L74 24 Z" fill="${hairColor.main}"/>`
                + `<path d="M90 33 L92 18 L79 25 Z" fill="#f6a5b5"/>`
                + `</g>`
        case 2: // White Fox Cap (iconic chibi fox hat)
            return `<g>`
                + `<path d="M23 39 C23 19 39 11 60 11 C81 11 97 19 97 39 C85 33 35 33 23 39 Z" fill="#f7f7fa"/>`
                + `<path d="M26 29 L24 7 L45 18 Z" fill="#f7f7fa"/>`
                + `<path d="M29 25 L28 13 L40 19 Z" fill="#f97316"/>`
                + `<path d="M94 29 L96 7 L75 18 Z" fill="#f7f7fa"/>`
                + `<path d="M91 25 L92 13 L80 19 Z" fill="#f97316"/>`
                + `<path d="M24 38 Q60 28 96 38 Q60 35 24 38 Z" fill="#f43f5e"/>`
                + `<circle cx="48" cy="24" r="2.2" fill="#f43f5e"/><circle cx="72" cy="24" r="2.2" fill="#f43f5e"/>`
                + `</g>`
        case 3: // Studio Headphones
            return `<g>`
                + `<path d="M22 57 C21 23 38 11 60 11 C82 11 99 23 98 57" fill="none" stroke="#2c3242" stroke-width="6.5" stroke-linecap="round"/>`
                + `<rect x="14" y="47" width="12" height="24" rx="6" fill="#2c3242"/>`
                + `<rect x="94" y="47" width="12" height="24" rx="6" fill="#2c3242"/>`
                + `<rect x="17" y="52" width="4.5" height="14" rx="2.2" fill="#38bdf8"/>`
                + `<rect x="98.5" y="52" width="4.5" height="14" rx="2.2" fill="#38bdf8"/>`
                + `</g>`
        case 4: // Side Ribbon Bow
            return `<g transform="translate(82 28) rotate(18)">`
                + `<path d="M0 0 L-12 -6 C-15 -1 -15 5 -12 8 Z" fill="#f43f5e"/>`
                + `<path d="M0 0 L12 -6 C15 -1 15 5 12 8 Z" fill="#f43f5e"/>`
                + `<circle cx="0" cy="1" r="3.2" fill="#be123c"/>`
                + `</g>`
        case 5: // Cozy Knit Beanie
            return `<g>`
                + `<path d="M23 41 C24 19 39 11 60 11 C81 11 96 19 97 41 Z" fill="#3b5f49"/>`
                + `<rect x="20" y="33" width="80" height="12" rx="6" fill="#2b4837"/>`
                + `<circle cx="60" cy="10" r="6" fill="#527d62"/>`
                + `</g>`
        case 6: // Little Green Sprout
            return `<g>`
                + `<path d="M60 19 Q60 10 56 6" fill="none" stroke="#22c55e" stroke-width="2.6" stroke-linecap="round"/>`
                + `<ellipse cx="51" cy="7" rx="7" ry="4" transform="rotate(-24 51 7)" fill="#4ade80"/>`
                + `<ellipse cx="66" cy="9" rx="6" ry="3.5" transform="rotate(20 66 9)" fill="#22c55e"/>`
                + `</g>`
        case 7: // Twin Star Hairpins
            return `<g fill="#fbbf24">`
                + `<polygon points="82,34 83.8,37.8 88,38.4 85,41.2 85.7,45.2 82,43.2 78.3,45.2 79,41.2 76,38.4 80.2,37.8"/>`
                + `<circle cx="72" cy="43" r="2.6" fill="#fde68a"/>`
                + `</g>`
        default:
            return ''
    }
}

export function beanSvg(recipeOrPreset, size = 26) {
    const r = typeof recipeOrPreset === 'object' && recipeOrPreset
        ? recipeOrPreset
        : (decodeBeanRecipe(recipeOrPreset) || decodeBeanRecipe(BEAN_PRESETS[0].recipe))
    const bg = BEAN_BACKGROUNDS[clampIdx(r.bg, BEAN_BACKGROUNDS)]
    const skin = BEAN_SKINS[clampIdx(r.skin, BEAN_SKINS)]
    const hc = BEAN_HAIR_COLORS[clampIdx(r.hairColor, BEAN_HAIR_COLORS)]
    const tilt = r.hair % 2 === 0 ? -4 : 4
    return `<svg class="gh-svg bean-svg" width="${size}" height="${size}" viewBox="0 0 120 120" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">`
        + `<rect width="120" height="120" rx="22" fill="${bg.hex}"/>`
        + `<circle cx="60" cy="64" r="46" fill="${bg.glow}" opacity="0.22"/>`
        + `<g transform="rotate(${tilt} 60 66)">`
        + renderHairBack(r.hair, hc)
        + renderOutfit(r.outfit, hc)
        // Neck + soft ears + plump chibi head
        + `<rect x="52" y="86" width="16" height="14" rx="6" fill="${skin.shadow}"/>`
        + `<circle cx="27" cy="66" r="7" fill="${skin.fill}"/>`
        + `<circle cx="93" cy="66" r="7" fill="${skin.fill}"/>`
        + `<path d="M26 61 C26 36 40 24 60 24 C80 24 94 36 94 61 C94 82 81 96 60 96 C39 96 26 82 26 61 Z" fill="${skin.fill}"/>`
        + renderExpression(r.expr, skin)
        + renderHairFront(r.hair, hc)
        + renderGlasses(r.glasses)
        + renderAccessory(r.acc, hc)
        + `</g>`
        + `</svg>`
}

// Legacy centered circle + sine-wave soul tail SVG (preserved for backward compatibility).
const SOUL_PATH =
    'M41.50 56.74 A26.5 26.5 0 1 1 48.69 52.58 '
    + 'C48.61 52.70 48.24 53.13 48.20 53.26 '
    + 'C48.16 53.40 47.65 53.66 48.46 53.41 '
    + 'C49.26 53.16 52.04 52.05 53.05 51.76 '
    + 'C54.07 51.46 54.10 51.62 54.55 51.66 '
    + 'C54.99 51.70 55.38 51.84 55.72 51.99 '
    + 'C56.06 52.14 56.31 52.33 56.58 52.58 '
    + 'C56.84 52.82 56.85 52.61 57.31 53.48 '
    + 'C57.76 54.34 58.95 57.04 59.28 57.75 '
    + 'C59.10 57.65 58.78 57.62 58.22 57.11 '
    + 'C57.66 56.60 56.46 55.18 55.94 54.71 '
    + 'C55.41 54.24 55.47 54.28 55.08 54.30 '
    + 'C54.69 54.32 54.56 54.24 53.58 54.82 '
    + 'C52.61 55.40 50.25 57.18 49.20 57.79 '
    + 'C48.15 58.41 47.96 58.41 47.28 58.51 '
    + 'C46.60 58.61 45.93 58.68 45.14 58.40 '
    + 'C44.36 58.12 43.19 57.10 42.58 56.83 '
    + 'C41.97 56.55 41.68 56.75 41.50 56.74 Z '
    + 'M23.4 23.2 A1.6 1.6 0 0 1 25.0 24.8 V37.2 A1.6 1.6 0 0 1 23.4 38.8 A1.6 1.6 0 0 1 21.8 37.2 V24.8 A1.6 1.6 0 0 1 23.4 23.2 Z '
    + 'M40.6 23.2 A1.6 1.6 0 0 1 42.2 24.8 V37.2 A1.6 1.6 0 0 1 40.6 38.8 A1.6 1.6 0 0 1 39.0 37.2 V24.8 A1.6 1.6 0 0 1 40.6 23.2 Z'

export function ghostSvg(preset, size = 26) {
    if (isNeutralPreset(preset)) return neutralShellSvg(preset, size)
    if (isBeanPreset(preset)) return beanSvg(preset, size)
    const c = resolveGhostColors(preset)
    // Legacy ghost-* / #rrggbb wrapped in the unified 1:1 rounded square card so older agents sit cleanly beside bean portraits
    return `<svg class="gh-svg" width="${size}" height="${size}" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">`
        + `<rect width="64" height="64" rx="12" fill="#1e2028"/>`
        + `<g transform="translate(6.4 6.4) scale(0.8)">`
        + `<path fill-rule="evenodd" d="${SOUL_PATH}" fill="${esc(c.body)}"/>`
        + `</g>`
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

export function avatarAssetUrl(relPath) {
    const clean = String(relPath || '').trim().replace(/^\/+/, '')
    if (!clean) return ''
    const q = new URLSearchParams({ path: clean })
    const tok = sessionKey()
    if (tok) q.set('token', tok)
    return `/api/app/avatar_asset?${q.toString()}`
}

let _irisRuntimePromise = null
let _irisRuntimeModule = null
let _irisLookPackPromise = null

export function setIrisProjectionRuntimeForTest(mod) {
    _irisRuntimeModule = mod || null
    _irisRuntimePromise = mod ? Promise.resolve(mod) : null
}

export async function loadIrisProjectionRuntime() {
    if (_irisRuntimeModule) return _irisRuntimeModule
    if (_irisRuntimePromise) return _irisRuntimePromise
    _irisRuntimePromise = (async () => {
        if (typeof window === 'undefined' || typeof fetch !== 'function') return null
        try {
            const url = avatarAssetUrl(IRIS_RUNTIME_ASSET)
            const probe = await fetch(url, { method: 'GET', credentials: 'same-origin' })
            if (!probe.ok) return null
            const ct = String(probe.headers?.get?.('content-type') || '').toLowerCase()
            if (!ct.includes('javascript')) return null
            const mod = await import(/* @vite-ignore */ url)
            _irisRuntimeModule = mod || null
            return _irisRuntimeModule
        } catch {
            return null
        }
    })()
    return _irisRuntimePromise
}

export async function loadIrisLookPack() {
    if (_irisLookPackPromise) return _irisLookPackPromise
    _irisLookPackPromise = (async () => {
        if (typeof window === 'undefined' || typeof fetch !== 'function') return null
        try {
            const out = {}
            for (const file of IRIS_LOOK_MODULES) {
                const url = avatarAssetUrl(`${IRIS_PACK_LOOK_BASE}/${file}`)
                const probe = await fetch(url, { method: 'GET', credentials: 'same-origin' })
                if (!probe.ok) return null
                const ct = String(probe.headers?.get?.('content-type') || '').toLowerCase()
                if (!ct.includes('javascript')) return null
                const key = file.replace(/\.mjs$/, '')
                out[key] = await import(/* @vite-ignore */ url)
            }
            return out
        } catch {
            return null
        }
    })()
    return _irisLookPackPromise
}

export async function preloadAvatarRuntime() {
    return loadIrisProjectionRuntime()
}

const _SKIN_ALLOWED_KEYS = [
    'schema',
    'pubkey_hex',
    'seed_hex',
    'iris_genome',
    'skeleton_3d',
    'bound_asset_opt',
    'witness_ext',
    'skin_hash',
    'signature_hex',
]

export function buildSkinMountState(identity) {
    const rawSkin = (identity && identity.iris_skin && typeof identity.iris_skin === 'object')
        ? identity.iris_skin
        : {
            schema: 'iris-skin-v2',
            seed_hex: String((identity && identity.iris_seed) || '').trim(),
            pubkey_hex: String((identity && identity.pubkey_hex) || '').trim(),
        }
    const cleanSkin = {}
    for (const k of _SKIN_ALLOWED_KEYS) {
        if (k in rawSkin && rawSkin[k] !== undefined) cleanSkin[k] = rawSkin[k]
    }
    if (!cleanSkin.schema) cleanSkin.schema = 'iris-skin-v2'
    const rawMounts = Array.isArray(rawSkin.mounts) ? rawSkin.mounts : (Array.isArray(identity && identity.mounts) ? identity.mounts : [])
    const validMounts = rawMounts.filter((m) => m && typeof m === 'object' && m.asset && m.mount)
    return {
        schema: 'skin-mount-v2',
        skin: cleanSkin,
        mounts: validMounts,
    }
}

export function buildOpticalPhysicalState({ target = 'projected_2d', size = 34, theme = '' } = {}) {
    const resolvedTheme = theme === 'light' || theme === 'dark'
        ? theme
        : ((typeof document !== 'undefined' && document.documentElement?.dataset?.theme === 'light') ? 'light' : 'dark')
    const px = Math.max(16, Math.min(2048, Math.round(Number(size) || 34)))
    return {
        target,
        viewport_px: px,
        theme: resolvedTheme,
        gaze_dx: 0,
        gaze_dy: 0,
        ambient_lux: resolvedTheme === 'light' ? 0.85 : 0.35,
        activity_pulse: 0,
        eye_index: 0,
    }
}

export function renderM3AvatarSvgSync(identity, { target = 'projected_2d', size = 34, theme = '' } = {}) {
    const rt = _irisRuntimeModule
    if (!rt || typeof rt.renderIrisSvg !== 'function') return ''
    if (!identity || (!identity.iris_skin && !identity.iris_seed)) return ''
    try {
        const state = buildSkinMountState(identity)
        const phys = buildOpticalPhysicalState({ target, size, theme })
        const svg = typeof rt.projectIrisEmbodiment === 'function'
            ? rt.renderIrisSvg(rt.projectIrisEmbodiment(state, phys))
            : rt.renderIrisSvg(state, phys)
        return (typeof svg === 'string' && svg.includes('<svg')) ? svg : ''
    } catch {
        return ''
    }
}

function _hashSeed(text) {
    const s = String(text || 'iris-default')
    let h1 = 0x811c9dc5
    let h2 = 0x9e3779b1
    for (let i = 0; i < s.length; i++) {
        const c = s.charCodeAt(i)
        h1 = Math.imul(h1 ^ c, 0x01000193) >>> 0
        h2 = Math.imul(h2 ^ (c + i), 0x85ebca6b) >>> 0
    }
    return [h1, h2]
}

export function proceduralIrisSvg(seedOrId, size = 26, { mounts = [] } = {}) {
    const [h1, h2] = _hashSeed(seedOrId)
    const hue = h1 % 360
    const hue2 = (hue + 28 + (h2 % 48)) % 360
    const sat = 46 + ((h1 >>> 8) % 28)
    const lum = 44 + ((h2 >>> 8) % 18)
    const gid = `ir_${h1.toString(16)}_${h2.toString(16)}`
    const limbal = `hsl(${hue}, ${Math.max(24, sat - 12)}%, ${Math.max(18, lum - 22)}%)`
    const outer = `hsl(${hue}, ${sat}%, ${lum}%)`
    const inner = `hsl(${hue2}, ${Math.min(82, sat + 10)}%, ${Math.min(72, lum + 14)}%)`
    const hasMount = Array.isArray(mounts) && mounts.length > 0
    const mountRing = hasMount
        ? `<circle cx="60" cy="60" r="44" fill="none" stroke="hsl(${(hue2 + 120) % 360}, 78%, 68%)" stroke-width="3.2" stroke-dasharray="10 6" opacity="0.82"/>`
        : ''
    const spokes = Array.from({ length: 12 }, (_, idx) => {
        const ang = (idx * 30 + (h2 % 30)) * (Math.PI / 180)
        const x1 = (60 + Math.cos(ang) * 19).toFixed(1)
        const y1 = (60 + Math.sin(ang) * 19).toFixed(1)
        const x2 = (60 + Math.cos(ang) * 41).toFixed(1)
        const y2 = (60 + Math.sin(ang) * 41).toFixed(1)
        return `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${inner}" stroke-width="1.6" stroke-linecap="round" opacity="0.45"/>`
    }).join('')
    return `<svg class="gh-svg iris-svg" data-avatar-tier="procedural_iris" width="${size}" height="${size}" viewBox="0 0 120 120" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">`
        + `<defs><radialGradient id="${gid}" cx="50%" cy="46%" r="52%">`
        + `<stop offset="0%" stop-color="${inner}"/>`
        + `<stop offset="68%" stop-color="${outer}"/>`
        + `<stop offset="100%" stop-color="${limbal}"/>`
        + `</radialGradient></defs>`
        + `<rect width="120" height="120" rx="22" fill="#181b24"/>`
        + `<circle cx="60" cy="60" r="46" fill="url(#${gid})" stroke="${limbal}" stroke-width="4"/>`
        + spokes
        + mountRing
        + `<circle cx="60" cy="60" r="18" fill="#11131a"/>`
        + `</svg>`
}

export function monogramAvatarSvg(label, size = 26, seed = '') {
    const raw = String(label || '?').trim()
    const ch = (raw[0] || '?').toUpperCase()
    const [h1] = _hashSeed(seed || raw)
    const hue = h1 % 360
    const bg = `hsl(${hue}, 32%, 28%)`
    const fg = `hsl(${hue}, 45%, 88%)`
    return `<svg class="gh-svg mono-svg" data-avatar-tier="monogram" width="${size}" height="${size}" viewBox="0 0 120 120" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">`
        + `<rect width="120" height="120" rx="22" fill="${bg}"/>`
        + `<text x="60" y="75" text-anchor="middle" font-size="52" font-weight="600" font-family="system-ui, sans-serif" fill="${fg}">${esc(ch)}</text>`
        + `</svg>`
}

export function resolveAvatarTier(identity, { previewDataUrl = '' } = {}) {
    if (previewDataUrl) return 'bound_asset'
    if (identity && (identity.has_avatar || identity.avatar_asset_path)) return 'bound_asset'
    const preset = String((identity && identity.avatar_preset) || '').trim()
    if (preset && (isBeanPreset(preset) || GHOST_PRESETS.some((g) => g.id === preset) || HEX_RE.test(preset))) {
        return 'bound_asset'
    }
    const irisSeed = (identity && ((identity.iris_skin && identity.iris_skin.seed_hex) || identity.iris_seed)) || ''
    if (irisSeed || preset === 'iris' || preset.startsWith('iris:')) return 'procedural_iris'
    if (preset === 'monogram' || (identity && identity.monogram)) return 'monogram'
    return 'neutral_shell'
}

export function renderAvatarHtml(identity, { size = 26, previewDataUrl = '', target = 'projected_2d', theme = '' } = {}) {
    if (previewDataUrl) {
        return `<img class="gh-img" data-avatar-tier="bound_asset" src="${esc(previewDataUrl)}" width="${size}" height="${size}" alt="">`
    }
    const url = avatarUrl(identity)
    if (url) {
        return `<img class="gh-img" data-avatar-tier="bound_asset" src="${esc(url)}" width="${size}" height="${size}" alt="">`
    }
    if (identity && identity.avatar_asset_path) {
        const assetSrc = avatarAssetUrl(identity.avatar_asset_path)
        if (assetSrc) {
            return `<img class="gh-img" data-avatar-tier="bound_asset" src="${esc(assetSrc)}" width="${size}" height="${size}" alt="">`
        }
    }
    const tier = resolveAvatarTier(identity)
    if (tier === 'procedural_iris') {
        const m3Svg = renderM3AvatarSvgSync(identity, { target, size, theme })
        if (m3Svg) {
            return `<span class="gh-m3-wrap" data-avatar-tier="procedural_iris" data-avatar-source="m3_runtime" style="display:inline-flex;width:${size}px;height:${size}px">${m3Svg}</span>`
        }
        const seed = (identity && ((identity.iris_skin && identity.iris_skin.seed_hex) || identity.iris_seed))
            || String((identity && identity.avatar_preset) || '').replace(/^iris:/, '')
            || (identity && identity.id)
            || 'iris'
        const mounts = (identity && identity.iris_skin && identity.iris_skin.mounts) || []
        return proceduralIrisSvg(seed, size, { mounts })
    }
    if (tier === 'monogram') {
        const label = (identity && (identity.monogram || identity.name || identity.id)) || '?'
        return monogramAvatarSvg(label, size, identity && identity.id)
    }
    const preset = (identity && identity.avatar_preset) || defaultPresetForId(identity && identity.id)
    return ghostSvg(preset, size)
}

export async function hydrateIrisCanvas(canvas, irisSkin, { size = 128, target = 'iris_disc', theme = '' } = {}) {
    if (!canvas || typeof canvas.getContext !== 'function') return { mode: 'none' }
    const rt = await loadIrisProjectionRuntime()
    if (rt && typeof rt.renderIrisSvg === 'function' && typeof Blob !== 'undefined' && typeof Image !== 'undefined') {
        try {
            const state = buildSkinMountState({ iris_skin: irisSkin })
            const phys = buildOpticalPhysicalState({ target, size, theme })
            const svg = typeof rt.projectIrisEmbodiment === 'function'
                ? rt.renderIrisSvg(rt.projectIrisEmbodiment(state, phys))
                : rt.renderIrisSvg(state, phys)
            if (typeof svg === 'string' && svg.includes('<svg')) {
                await new Promise((resolve, reject) => {
                    const blob = new Blob([svg], { type: 'image/svg+xml;charset=utf-8' })
                    const blobUrl = URL.createObjectURL(blob)
                    const img = new Image()
                    img.onload = () => {
                        try {
                            canvas.width = size
                            canvas.height = size
                            const c2 = canvas.getContext('2d')
                            c2.clearRect(0, 0, size, size)
                            c2.drawImage(img, 0, 0, size, size)
                            resolve()
                        } catch (err) {
                            reject(err)
                        } finally {
                            URL.revokeObjectURL(blobUrl)
                        }
                    }
                    img.onerror = () => {
                        URL.revokeObjectURL(blobUrl)
                        reject(new Error('Failed to rasterize M3 iris SVG'))
                    }
                    img.src = blobUrl
                })
                return { mode: 'm3_runtime' }
            }
        } catch { /* fall through to deterministic local canvas render */ }
    }
    if (rt && typeof rt.renderIris === 'function') {
        try {
            rt.renderIris(canvas, irisSkin, { size })
            return { mode: 'm3_runtime' }
        } catch { /* fall through to deterministic local canvas render */ }
    }
    const ctx = canvas.getContext('2d')
    if (!ctx) return { mode: 'none' }
    canvas.width = size
    canvas.height = size
    const seed = (irisSkin && (irisSkin.seed_hex || irisSkin.pubkey_hex)) || 'default'
    const [h1, h2] = _hashSeed(seed)
    const hue = h1 % 360
    const hue2 = (hue + 32 + (h2 % 40)) % 360
    const cx = size / 2
    const cy = size / 2
    const r = size * 0.42
    ctx.clearRect(0, 0, size, size)
    const grad = ctx.createRadialGradient(cx, cy * 0.94, r * 0.15, cx, cy, r)
    grad.addColorStop(0, `hsl(${hue2}, 62%, 58%)`)
    grad.addColorStop(0.7, `hsl(${hue}, 54%, 44%)`)
    grad.addColorStop(1, `hsl(${hue}, 38%, 22%)`)
    ctx.beginPath()
    ctx.arc(cx, cy, r, 0, Math.PI * 2)
    ctx.fillStyle = grad
    ctx.fill()
    ctx.beginPath()
    ctx.arc(cx, cy, r * 0.36, 0, Math.PI * 2)
    ctx.fillStyle = '#11131a'
    ctx.fill()
    return { mode: 'local_fallback' }
}

export function renderOwnerAvatarHtml(ownerProfile, { size = 28, previewDataUrl = '' } = {}) {
    const prof = ownerProfile && typeof ownerProfile === 'object'
        ? { id: '_owner', avatar_preset: 'shell-owner', ...ownerProfile }
        : { id: '_owner', avatar_preset: 'shell-owner', has_avatar: false }
    return renderAvatarHtml(prof, { size, previewDataUrl })
}

// Rasterize any bean-eyed SVG preset/recipe into a 256x256 PNG data URL for Character Card V3 / export.
export function beanSvgToPngDataUrl(recipeOrPreset, size = 256) {
    return new Promise((resolve, reject) => {
        const svg = beanSvg(recipeOrPreset, size)
        const blob = new Blob([svg], { type: 'image/svg+xml;charset=utf-8' })
        const url = URL.createObjectURL(blob)
        const img = new Image()
        img.onload = () => {
            try {
                const canvas = document.createElement('canvas')
                canvas.width = size
                canvas.height = size
                const ctx = canvas.getContext('2d')
                ctx.clearRect(0, 0, size, size)
                ctx.drawImage(img, 0, 0, size, size)
                resolve(canvas.toDataURL('image/png'))
            } catch (e) {
                reject(e)
            } finally {
                URL.revokeObjectURL(url)
            }
        }
        img.onerror = () => {
            URL.revokeObjectURL(url)
            reject(new Error('Could not rasterize bean avatar'))
        }
        img.src = url
    })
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

function renderStudioSlotSwatches(slot, items, selectedIdx, colorProp = null) {
    return items.map((item) => {
        const on = item.id === selectedIdx
        if (colorProp) {
            return `<button type="button" class="av-swatch${on ? ' on' : ''}" data-av-slot="${slot}" data-av-val="${item.id}" title="${esc(tt(item.label.zh, item.label.en))}" style="--dot:${esc(item[colorProp])}"></button>`
        }
        return `<button type="button" class="av-chip${on ? ' on' : ''}" data-av-slot="${slot}" data-av-val="${item.id}">${esc(tt(item.label.zh, item.label.en))}</button>`
    }).join('')
}

export function renderAvatarPickerHtml({ preset = 'bean-neon', previewDataUrl = '', existingIdentity = null } = {}) {
    const resolvedPreset = preset || 'bean-neon'
    const recipe = decodeBeanRecipe(resolvedPreset) || decodeBeanRecipe(BEAN_PRESETS[0].recipe)
    const resolvedGhost = resolveGhostColors(resolvedPreset)
    const isCustomHex = HEX_RE.test(String(resolvedPreset || '').trim())
    const hasCustomImg = !!(previewDataUrl || (existingIdentity && existingIdentity.has_avatar))
    const previewHtml = renderAvatarHtml(
        previewDataUrl ? null : (hasCustomImg ? existingIdentity : { avatar_preset: resolvedPreset }),
        { size: 64, previewDataUrl },
    )
    return `<div class="av-pick av-studio" data-av-pick data-av-mode="presets">`
        + `<div class="av-top">`
        + `<div class="av-prev" data-av-prev>${previewHtml}</div>`
        + `<div class="av-top-side">`
        + `<div class="av-tabs" role="tablist">`
        + `<button type="button" class="av-tab on" role="tab" aria-selected="true" data-av-tab="presets">${tt('精选', 'Presets')}</button>`
        + `<button type="button" class="av-tab" role="tab" aria-selected="false" data-av-tab="studio">${tt('捏脸', 'Studio')}</button>`
        + `<button type="button" class="av-tab" role="tab" aria-selected="false" data-av-tab="image">${tt('图片 / AI', 'Image / AI')}</button>`
        + `</div>`
        + `<div class="av-acts">`
        + `<button type="button" class="lb" data-av-random>${tt('随机换一个', 'Randomize')}</button>`
        + `<button type="button" class="lb" data-av-neutral>${tt('无形象默认', 'Neutral default')}</button>`
        + `<label class="lb av-up"><span>${tt('上传图片', 'Upload')}</span><input type="file" accept="image/*" data-av-file hidden></label>`
        + `<button type="button" class="lb av-reset" data-av-reset${hasCustomImg ? '' : ' hidden'}>${tt('清除图片', 'Remove image')}</button>`
        + `</div>`
        + `</div>`
        + `</div>`
        // Pane 1: Curated 16 Bean-Eyed Presets + Legacy Ghost toggle
        + `<div class="av-pane" data-av-pane="presets">`
        + `<div class="av-bean-grid" role="radiogroup" aria-label="${tt('豆豆眼精选头像', 'Bean-eyed avatar presets')}">`
        + BEAN_PRESETS.map((p) => {
            const on = !hasCustomImg && resolvedPreset === p.id
            return `<button type="button" class="av-bean-card${on ? ' on' : ''}" data-av-preset="${esc(p.id)}" role="radio" aria-checked="${on}" title="${esc(tt(p.label.zh, p.label.en))}">`
                + `${beanSvg(p.recipe, 40)}</button>`
        }).join('')
        + `</div>`
        + `<details class="av-legacy">`
        + `<summary>${tt('经典鬼魂色块', 'Classic ghost colors')}</summary>`
        + `<div class="av-swatches" role="radiogroup" aria-label="${tt('鬼魂头像颜色', 'Ghost avatar color')}">`
        + GHOST_PRESETS.map((p) => {
            const on = !hasCustomImg && resolvedPreset === p.id
            return `<button type="button" class="av-dot${on ? ' on' : ''}" data-av-preset="${esc(p.id)}" role="radio" aria-checked="${on}" title="${esc(tt(p.label.zh, p.label.en))}" style="--dot:${esc(p.body)}"></button>`
        }).join('')
        + `<label class="av-dot av-custom${!hasCustomImg && isCustomHex ? ' on' : ''}" title="${tt('自定义颜色', 'Custom color')}" style="--dot:${esc(resolvedGhost.hex)}">`
        + `<input type="color" data-av-color value="${esc(resolvedGhost.hex)}" aria-label="${tt('自定义颜色', 'Custom color')}">`
        + `<span class="av-plus" aria-hidden="true">+</span></label>`
        + `</div>`
        + `</details>`
        + `</div>`
        // Pane 2: Layered Bean-Eyed Studio (7 slots)
        + `<div class="av-pane" data-av-pane="studio" hidden>`
        + `<div class="av-studio-grid">`
        + `<div class="av-slot-row"><span>${tt('背景', 'Backdrop')}</span><div class="av-slot-opts">${renderStudioSlotSwatches('bg', BEAN_BACKGROUNDS, recipe.bg, 'hex')}</div></div>`
        + `<div class="av-slot-row"><span>${tt('肤色', 'Skin')}</span><div class="av-slot-opts">${renderStudioSlotSwatches('skin', BEAN_SKINS, recipe.skin, 'fill')}</div></div>`
        + `<div class="av-slot-row"><span>${tt('发色', 'Hair color')}</span><div class="av-slot-opts">${renderStudioSlotSwatches('hairColor', BEAN_HAIR_COLORS, recipe.hairColor, 'main')}</div></div>`
        + `<div class="av-slot-row"><span>${tt('表情', 'Expression')}</span><div class="av-slot-opts">${renderStudioSlotSwatches('expr', BEAN_EXPRESSIONS, recipe.expr)}</div></div>`
        + `<div class="av-slot-row"><span>${tt('发型', 'Hair')}</span><div class="av-slot-opts">${renderStudioSlotSwatches('hair', BEAN_HAIRSTYLES, recipe.hair)}</div></div>`
        + `<div class="av-slot-row"><span>${tt('头饰', 'Headgear')}</span><div class="av-slot-opts">${renderStudioSlotSwatches('acc', BEAN_ACCESSORIES, recipe.acc)}</div></div>`
        + `<div class="av-slot-row"><span>${tt('眼镜', 'Eyewear')}</span><div class="av-slot-opts">${renderStudioSlotSwatches('glasses', BEAN_GLASSES, recipe.glasses)}</div></div>`
        + `<div class="av-slot-row"><span>${tt('穿搭', 'Outfit')}</span><div class="av-slot-opts">${renderStudioSlotSwatches('outfit', BEAN_OUTFITS, recipe.outfit)}</div></div>`
        + `</div>`
        + `</div>`
        // Pane 3: Image Upload + AI Bean-Eyed Style Prompt
        + `<div class="av-pane" data-av-pane="image" hidden>`
        + `<div class="av-ai-box">`
        + `<div class="av-ai-head"><span>${tt('豆豆眼风格转绘提示词', 'Bean-eyed style prompt')}</span>`
        + `<button type="button" class="lb" data-av-copy-prompt>${tt('复制提示词', 'Copy prompt')}</button></div>`
        + `<textarea class="av-prompt-txt" readonly rows="3">${esc(BEAN_AI_STYLE_PROMPT)}</textarea>`
        + `</div>`
        + `</div>`
        + `</div>`
}

export function wireAvatarPicker(root, state, { onChange } = {}) {
    const wrap = root.querySelector('[data-av-pick]')
    if (!wrap) return
    const prev = wrap.querySelector('[data-av-prev]')
    const colorInput = wrap.querySelector('[data-av-color]')
    const customLabel = colorInput && colorInput.closest('.av-custom')
    const fileInput = wrap.querySelector('[data-av-file]')
    const resetBtn = wrap.querySelector('[data-av-reset]')
    const randomBtn = wrap.querySelector('[data-av-random]')
    const neutralBtn = wrap.querySelector('[data-av-neutral]')
    const copyPromptBtn = wrap.querySelector('[data-av-copy-prompt]')

    const currentRecipe = () => decodeBeanRecipe(state.avatarPreset) || decodeBeanRecipe(BEAN_PRESETS[0].recipe)

    const refresh = () => {
        const hasImg = !!(state.avatarDataUrl || (state.existingHasAvatar && !state.clearCustomAvatar))
        prev.innerHTML = renderAvatarHtml(
            state.avatarDataUrl ? null : (hasImg ? state.existingIdentity : { avatar_preset: state.avatarPreset }),
            { size: 64, previewDataUrl: state.avatarDataUrl || '' },
        )
        const basePreset = stripAvatarGenome(state.avatarPreset)
        const isHex = HEX_RE.test(basePreset)
        wrap.querySelectorAll('[data-av-preset]').forEach((b) => {
            const on = !hasImg && b.dataset.avPreset === basePreset
            b.classList.toggle('on', on)
            b.setAttribute('aria-checked', on ? 'true' : 'false')
        })
        const r = currentRecipe()
        wrap.querySelectorAll('[data-av-slot]').forEach((b) => {
            const slot = b.dataset.avSlot
            const val = Number(b.dataset.avVal)
            b.classList.toggle('on', !hasImg && r[slot] === val)
        })
        if (customLabel) {
            const c = resolveGhostColors(state.avatarPreset)
            customLabel.classList.toggle('on', !hasImg && isHex)
            customLabel.style.setProperty('--dot', c.hex)
            if (colorInput && colorInput.value.toLowerCase() !== c.hex.toLowerCase()) colorInput.value = c.hex
        }
        if (resetBtn) resetBtn.hidden = !hasImg
    }

    // Mode tabs
    wrap.querySelectorAll('[data-av-tab]').forEach((btn) => {
        btn.onclick = () => {
            const mode = btn.dataset.avTab
            wrap.dataset.avMode = mode
            wrap.querySelectorAll('[data-av-tab]').forEach((t) => {
                const on = t.dataset.avTab === mode
                t.classList.toggle('on', on)
                t.setAttribute('aria-selected', on ? 'true' : 'false')
            })
            wrap.querySelectorAll('[data-av-pane]').forEach((p) => {
                p.hidden = p.dataset.avPane !== mode
            })
        }
    })

    // Curated presets (bean + legacy ghost)
    wrap.querySelectorAll('[data-av-preset]').forEach((b) => {
        b.onclick = () => {
            state.avatarPreset = b.dataset.avPreset
            state.avatarDataUrl = ''
            state.clearCustomAvatar = true
            refresh()
            if (onChange) onChange(state)
        }
    })

    // Studio modular slots
    wrap.querySelectorAll('[data-av-slot]').forEach((b) => {
        b.onclick = () => {
            const next = { ...currentRecipe(), [b.dataset.avSlot]: Number(b.dataset.avVal) }
            state.avatarPreset = encodeBeanRecipe(next)
            state.avatarDataUrl = ''
            state.clearCustomAvatar = true
            refresh()
            if (onChange) onChange(state)
        }
    })

    if (randomBtn) {
        randomBtn.onclick = () => {
            state.avatarPreset = randomBeanRecipe()
            state.avatarDataUrl = ''
            state.clearCustomAvatar = true
            refresh()
            if (onChange) onChange(state)
        }
    }

    if (neutralBtn) {
        neutralBtn.onclick = () => {
            const targetId = (state.existingIdentity && state.existingIdentity.id) || ''
            state.avatarPreset = defaultPresetForId(targetId || 'default')
            state.avatarDataUrl = ''
            state.clearCustomAvatar = true
            refresh()
            if (onChange) onChange(state)
        }
    }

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
            if (!isBeanPreset(state.avatarPreset)) state.avatarPreset = BEAN_PRESETS[0].id
            refresh()
            if (onChange) onChange(state)
        }
    }

    if (copyPromptBtn) {
        copyPromptBtn.onclick = async () => {
            try {
                if (navigator.clipboard && navigator.clipboard.writeText) {
                    await navigator.clipboard.writeText(BEAN_AI_STYLE_PROMPT)
                }
                const prevText = copyPromptBtn.textContent
                copyPromptBtn.textContent = tt('已复制', 'Copied')
                setTimeout(() => { copyPromptBtn.textContent = prevText }, 1500)
            } catch { /* ignore clipboard denial */ }
        }
    }

    refresh()
}
