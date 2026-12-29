// The page's fixed text follows its language: general.language, or the browser's ("system").
// Conversation content is shown as it was written.
//
// English and Chinese are written into the page's own calls: `tt(zh, en)` picks one of the two
// strings the caller already has. A community language needs no such call site changed: its
// catalog (ui/static/locales/<code>.json) is keyed by the English string, and a string it does
// not have falls back to that English one.

import { WORDS } from './words.js'

let lang = detect()
let catalog = {}
let wanted = null
const listeners = new Set()

function detect() {
    return (navigator.language || 'en').toLowerCase().startsWith('zh') ? 'zh' : 'en'
}

// A language the page writes itself: the two it holds in its calls, and the community catalogs
// it loads. A code without a catalog file simply reads English.
const written = (code) => code === 'zh' || code === 'en'
export const localeUrl = (code) => `/static/locales/${encodeURIComponent(code)}.json`
export const htmlLang = (code) => (code === 'zh' ? 'zh-CN' : code)

// Called when a community catalog arrives (the page redraws its fixed text once).
export function onLanguageChange(listener) {
    listeners.add(listener)
    return () => listeners.delete(listener)
}

async function load(code) {
    try {
        const answer = await fetch(localeUrl(code), { headers: { accept: 'application/json' } })
        if (!answer.ok) return {}
        const entries = await answer.json()
        return entries && typeof entries === 'object' && !Array.isArray(entries) ? entries : {}
    } catch {
        return {}
    }
}

// The entries of a community language, for a caller that already has them (tests, a page that
// fetched them itself). `null` forgets them.
export function useCatalog(code, entries) {
    if (code !== lang) return
    catalog = entries && typeof entries === 'object' ? entries : {}
    for (const listener of [...listeners]) listener(code)
}

export function setLanguage(choice) {
    const next = choice === 'zh' || choice === 'en' || (typeof choice === 'string' && /^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$/.test(choice))
        ? choice : detect()
    lang = next
    catalog = {}
    document.documentElement.lang = htmlLang(next)
    if (written(next)) return
    wanted = next
    load(next).then((entries) => {
        if (wanted !== next || lang !== next) return
        catalog = entries
        for (const listener of [...listeners]) listener(next)
    })
}
export const language = () => lang
// The English string is the key of a community catalog; what it lacks is read in English.
export const tt = (zh, en) => (lang === 'zh' ? zh : lang === 'en' ? en : (catalog[en] ?? en))
// What every frontend calls `name` of `group` (words.js); one that is not there is shown as it is. `given` fills in `{…}`.
export const word = (group, name, given = {}) => {
    const found = Object.hasOwn(WORDS[group], name) ? WORDS[group][name] : null
    return found ? tt(...found).replace(/\{(\w+)\}/g, (whole, key) => given[key] ?? whole) : String(name ?? '')
}
// A problem as the host says it, in English and in Chinese where it can (problems.py): what went wrong and what to do, each a line.
// After a Chinese one there is no English sentence.
export const problemSaid = (said) => (lang === 'zh' && said.error_zh ? { error: said.error_zh, fix: said.fix_zh || '' } : { error: said.error || '', fix: said.fix || '' })
export const problemLines = (said) => (said ? Object.values(problemSaid(said)).filter(Boolean) : [])

export const GLOBAL_SECTIONS = [
    ['general', '通用', 'General'],
    ['model', '模型与外部 Agent', 'Models & External Agents'],
    ['safety', '命令行任务', 'Command-line Tasks'],
    ['rules', '规则', 'Rules'],
    ['skills', '技能', 'Skills'],
    ['mcp', 'MCP 服务', 'MCP'],
    ['packages', '扩展包', 'Packages'],
    ['about', '数据与关于', 'Data & About'],
]
export const IDENTITY_SECTIONS = [
    ['profile', '概览', 'Profile'],
    ['channels', '渠道', 'Channels'],
    ['tools', '工具与权限', 'Tools & Permissions'],
    ['budget', '额度', 'Budget'],
    ['usage', '用量', 'Usage'],
]
export const SECTIONS = [...GLOBAL_SECTIONS, ...IDENTITY_SECTIONS]
const ALL_SECTIONS = [
    ...SECTIONS,
    ['models', '模型与外部 Agent', 'Models & External Agents'],
    ['permissions', '命令行任务', 'Command-line Tasks'],
    ['computer', '命令行任务', 'Command-line Tasks'],
    ['instructions', '规则', 'Rules'],
    ['connectors', 'MCP 服务', 'MCP'],
    ['integrations', 'MCP 服务', 'MCP'],
    ['personalization', '概览', 'Profile'],
    ['data', '概览', 'Profile'],
    ['access', '工具与权限', 'Tools & Permissions'],
]
export const sectionName = (id) => { const s = ALL_SECTIONS.find((x) => x[0] === id); return s ? tt(s[1], s[2]) : id }

// the five outcomes, as every frontend names them
export const OUTCOME = { done: ['完成', 'done'], refused: ['拒绝', 'refused'], failed: ['失败', 'failed'], cancelled: ['取消', 'cancelled'],
    unknown: ['不确定', 'unknown'], pending: ['进行中', 'in progress'], missed: ['错过', 'missed'] }
export const outcome = (end) => { const o = OUTCOME[end] || OUTCOME.unknown; return tt(o[0], o[1]) }

// One way to write a time, everywhere. The plain form names a moment: 17:59, 昨天 17:59, 12月21日 17:59.
// `age` counts the last hour instead (for a list that keeps itself fresh), `brief` leaves the clock
// off another day (for a narrow row), and `day: false` is the clock alone.
export function when(seconds, { day = true, age = false, brief = false, now = new Date() } = {}) {
    if (!seconds) return ''
    const d = new Date(seconds * 1000)
    const hm = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
    if (!day) return hm
    const past = (now - d) / 60000
    if (age && past > -1 && past < 1) return tt('刚刚', 'Now')
    if (age && past >= 1 && past < 60) return tt(`${Math.floor(past)} 分钟前`, `${Math.floor(past)}m ago`)
    const midnight = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate())
    const days = Math.round((midnight(d) - midnight(now)) / 86400000)
    if (!days) return hm
    const month = d.toLocaleDateString('en', { month: 'short' }), sameYear = d.getFullYear() === now.getFullYear()
    const name = days === -1 ? tt('昨天', 'Yesterday') : days === 1 ? tt('明天', 'Tomorrow')
        : tt(`${sameYear ? '' : `${d.getFullYear()}年`}${d.getMonth() + 1}月${d.getDate()}日`, `${month} ${d.getDate()}${sameYear ? '' : `, ${d.getFullYear()}`}`)
    return brief ? name : `${name} ${hm}`
}
export const usd = (v) => {
    const n = Number(v) || 0
    return n > 0 && n < 0.01 ? `$${n.toFixed(4)}` : `$${n.toFixed(2)}`
}
export function formatDuration(seconds, { calls = 0 } = {}) {
    const s = Number(seconds) || 0
    if (s <= 0) return calls > 0 ? '—' : tt('0 秒', '0 s')
    if (s < 1) return `${Math.round(s * 1000)}ms`
    if (s < 60) return tt(`${s.toFixed(1)} 秒`, `${s.toFixed(1)}s`)
    const m = Math.floor(s / 60), r = Math.round(s % 60)
    if (m < 60) return tt(`${m} 分 ${r} 秒`, `${m}m ${r}s`)
    return tt(`${Math.floor(m / 60)} 小时 ${m % 60} 分`, `${Math.floor(m / 60)}h ${m % 60}m`)
}
export const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (m) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[m])

// a model id as people read it: deepseek/deepseek-v4.1-flash → DeepSeek V4.1 Flash
const BRANDS = { deepseek: 'DeepSeek', openai: 'OpenAI', gpt: 'GPT', glm: 'GLM', qwen: 'Qwen', claude: 'Claude', gemini: 'Gemini', grok: 'Grok', kimi: 'Kimi' }
export function modelName(id) {
    if (!id) return ''
    return String(id).split('/').pop().split(/[-_:]/).map((w) => BRANDS[w.toLowerCase()] || (/^v?\d/.test(w) ? w.toUpperCase() : w.charAt(0).toUpperCase() + w.slice(1))).join(' ')
}
