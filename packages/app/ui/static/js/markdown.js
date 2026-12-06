// Single pure Markdown + offline KaTeX math rendering pipeline (`renderMarkdown(raw)`).
// Exports both `renderMarkdown` and `markdown` (alias) so every surface shares one pipeline:
//   1. Render Markdown natively via ESM Marked v18 with native block & inline KaTeX tokenizer
//      extensions (`$$...$$`, `\[...\]`, `$...$`, `\(...\)`) and `emStrongMask` hook.
//      Because GFM block/table parsing runs before inline tokenization, math delimiters never
//      cross table cell boundaries (`|`), break blockquotes/lists, or collide with code spans.
//   2. Render matched math tokens with offline vendored KaTeX (`throwOnError: false`, `trust: false`)
//      wrapped in horizontally scrollable `.math-block` containers for display math or `.math-inline`.
//   3. Highlight code blocks with highlight.js + header/copy button, wire clickable file paths,
//      wrap tables in `.tbl`, and decode Marked v18 pre-escaped codespans.
//   4. Sanitize final HTML via ESM DOMPurify when DOM is available, preserving KaTeX HTML/MathML/SVG
//      and code-block copy buttons while stripping XSS.
import { Marked } from '../vendor/marked.js'
import DOMPurify from '../vendor/dompurify.js'

let defaultKatex = (typeof globalThis !== 'undefined' && globalThis.katex) || null
if (!defaultKatex && typeof process !== 'undefined' && process.versions && process.versions.node) {
    const nodeMod = 'node:module'
    const { createRequire } = await import(nodeMod)
    defaultKatex = createRequire(import.meta.url)('../vendor/katex/katex.min.js')
}

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
const unescBasic = (s) => String(s ?? '').replace(/&(?:#39|apos|quot|gt|lt|amp);/g, (m) => ({
    '&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#39;': "'", '&apos;': "'",
}[m] || m))

const labelCopy = () => {
    try {
        const lang = (typeof document !== 'undefined' && document.documentElement.lang) || ''
        return lang.toLowerCase().startsWith('zh') ? '复制' : 'Copy'
    } catch { return 'Copy' }
}
const labelCode = () => {
    try {
        const lang = (typeof document !== 'undefined' && document.documentElement.lang) || ''
        return lang.toLowerCase().startsWith('zh') ? '代码' : 'code'
    } catch { return 'code' }
}

const FILE_PATH = /^([a-z0-9_.-]+(?:\/[a-z0-9_.-]+)+\.[a-z0-9]{1,10}|[a-z0-9_.-]+\.(?:py|js|mjs|ts|tsx|jsx|rs|go|c|h|cpp|java|json|toml|ya?ml|md|css|html|sh|ps1|sql|pdf))(?::(\d+))?$/i
const SAFE_HREF = /^(https?:\/\/|mailto:)/i

function localPdfPath(value, link = false) {
    const uri = /^file:\/\/(?:localhost)?(\/[^?#]*)(?:[?#].*)?$/i.exec(value)
    let path = uri ? uri[1] : value
    if (link || uri) {
        try { path = decodeURIComponent(path) } catch { return null }
    }
    path = path.replaceAll('\\', '/')
    if (uri) path = path.replace(/^\/(?=[a-z]:\/)/i, '')
    if (!/^(?:\/(?!\/)|[a-z]:\/)[^:\x00-\x1f\x7f]*\.pdf$/i.test(path)) return null
    return uri ? value : path
}

const localPathButton = (path, label) => `<button type="button" class="md-file" data-act="open-local-path" data-arg="${esc(path)}">${label}</button>`

const PURIFY_CONFIG = {
    USE_PROFILES: { html: true, mathMl: true, svg: true, svgFilters: true },
    ADD_TAGS: ['button', 'semantics', 'annotation'],
    ADD_ATTR: ['data-act', 'data-arg', 'target', 'rel', 'type', 'encoding', 'xmlns', 'aria-hidden', 'focusable'],
}

function isEscaped(src, idx) {
    let slashes = 0
    for (let i = idx - 1; i >= 0 && src[i] === '\\'; i--) slashes++
    return (slashes % 2) === 1
}

function isSpace(ch) {
    return ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r'
}

function findUnescapedClose(src, from, closeStr) {
    const limit = src.length - closeStr.length
    for (let k = from; k <= limit; k++) {
        if (src.startsWith(closeStr, k) && !isEscaped(src, k)) return k
    }
    return -1
}

function matchBlockMath(src) {
    let lead = 0
    while (lead < 3 && lead < src.length && src[lead] === ' ') lead++
    let closeStr = ''
    if (src[lead] === '$' && src[lead + 1] === '$') closeStr = '$$'
    else if (src[lead] === '\\' && src[lead + 1] === '[') closeStr = '\\]'
    else return null

    const found = findUnescapedClose(src, lead + 2, closeStr)
    if (found === -1) return null

    const after = src.slice(found + 2)
    const trail = after.match(/^[ \t]*(?:\n+|$)/)
    if (!trail) return null

    const tex = src.slice(lead + 2, found).trim()
    if (!tex) return null
    return { raw: src.slice(0, found + 2 + trail[0].length), tex }
}

function matchInlineDollar(src, start, prevCh) {
    if (src[start] !== '$' || src[start + 1] === '$' || start + 1 >= src.length) return null
    if (isSpace(src[start + 1]) || /[A-Za-z0-9_]/.test(prevCh)) return null

    const n = src.length
    for (let k = start + 1; k < n; k++) {
        if (src[k] === '\n' && src[k + 1] === '\n') break
        if (src[k] === '`' && !isEscaped(src, k)) break
        if (src[k] === '$' && !isEscaped(src, k)) {
            if (src[k + 1] === '$') break
            const prev = src[k - 1]
            const next = src[k + 1] || ''
            if (!isSpace(prev) && !/[A-Za-z0-9_]/.test(next)) {
                const tex = src.slice(start + 1, k).trim()
                return tex ? { end: k + 1, tex } : null
            }
            break
        }
    }
    return null
}

function maskMathForEmStrong(src) {
    if (!src || !src.includes('$')) return src
    const n = src.length
    let out = ''
    let i = 0
    while (i < n) {
        if (src[i] === '$' && src[i + 1] === '$') {
            const found = findUnescapedClose(src, i + 2, '$$')
            if (found !== -1 && src.slice(i + 2, found).trim()) {
                out += 'a'.repeat(found + 2 - i)
                i = found + 2
                continue
            }
            out += '$$'
            i += 2
            continue
        }
        if (src[i] === '$') {
            const prevCh = i > 0 ? src[i - 1] : ''
            const match = matchInlineDollar(src, i, prevCh)
            if (match) {
                out += 'a'.repeat(match.end - i)
                i = match.end
                continue
            }
        }
        out += src[i]
        i++
    }
    return out
}

let activeKatex = null

function renderMath(tex, display) {
    const lib = activeKatex || (typeof globalThis !== 'undefined' && globalThis.katex) || defaultKatex
    let rendered
    if (lib && typeof lib.renderToString === 'function') {
        try {
            rendered = lib.renderToString(tex, { displayMode: display, throwOnError: false, trust: false, strict: 'ignore' })
        } catch {
            rendered = `<code>${esc(display ? `$$${tex}$$` : `$${tex}$`)}</code>`
        }
    } else {
        rendered = `<code>${esc(display ? `$$${tex}$$` : `$${tex}$`)}</code>`
    }
    return display ? `<div class="math-block">${rendered}</div>` : `<span class="math-inline">${rendered}</span>`
}

const mathBlockExtension = {
    name: 'mathBlock',
    level: 'block',
    start(src) {
        const re = /\n {0,3}(?:\$\$|\\\[)/g
        let m
        while ((m = re.exec(src)) !== null) {
            if (matchBlockMath(src.slice(m.index + 1))) return m.index
        }
        return undefined
    },
    tokenizer(src) {
        const match = matchBlockMath(src)
        if (!match) return undefined
        return { type: 'mathBlock', raw: match.raw, tex: match.tex }
    },
    renderer(token) {
        return renderMath(token.tex, true)
    },
}

const mathInlineExtension = {
    name: 'mathInline',
    level: 'inline',
    start(src) {
        const m = src.match(/\$|\\[\(\[]/)
        return m ? m.index : undefined
    },
    tokenizer(src, tokens) {
        if (src[0] === '\\' && src[1] === '[') {
            const found = findUnescapedClose(src, 2, '\\]')
            if (found !== -1) {
                const tex = src.slice(2, found).trim()
                if (tex) return { type: 'mathInline', raw: src.slice(0, found + 2), tex, display: true }
            }
            return undefined
        }
        if (src[0] === '\\' && src[1] === '(') {
            const found = findUnescapedClose(src, 2, '\\)')
            if (found !== -1) {
                const tex = src.slice(2, found).trim()
                if (tex) return { type: 'mathInline', raw: src.slice(0, found + 2), tex, display: false }
            }
            return undefined
        }
        if (src[0] === '$' && src[1] === '$') {
            const found = findUnescapedClose(src, 2, '$$')
            if (found !== -1) {
                const tex = src.slice(2, found).trim()
                if (tex) return { type: 'mathInline', raw: src.slice(0, found + 2), tex, display: true }
            }
            return { type: 'text', raw: '$$', text: '$$' }
        }
        if (src[0] === '$') {
            const prevTok = tokens.length ? tokens[tokens.length - 1] : null
            const prevRaw = prevTok ? String(prevTok.raw || '') : ''
            const prevCh = prevRaw ? prevRaw[prevRaw.length - 1] : ''
            if (prevCh === '$' && prevTok && prevTok.type === 'text') return undefined
            const match = matchInlineDollar(src, 0, prevCh)
            if (match) return { type: 'mathInline', raw: src.slice(0, match.end), tex: match.tex, display: false }
        }
        return undefined
    },
    renderer(token) {
        return renderMath(token.tex, Boolean(token.display))
    },
}

function renderCodeBlock(body, lang) {
    const cleanLang = String(lang || '').trim().split(/\s+/)[0] || ''
    let rendered = esc(body), cls = ''
    if (typeof window !== 'undefined' && window.hljs) {
        try {
            if (cleanLang && window.hljs.getLanguage(cleanLang)) {
                rendered = window.hljs.highlight(body, { language: cleanLang, ignoreIllegals: true }).value
                cls = ' class="hljs"'
            } else if (!cleanLang && body.length < 20000) {
                rendered = window.hljs.highlightAuto(body).value
                cls = ' class="hljs"'
            }
        } catch { /* fallback */ }
    }
    return `<div class="cb"><div class="cb-h"><span class="cb-lang">${esc(cleanLang || labelCode())}</span><button type="button" data-act="copy-code">${esc(labelCopy())}</button></div><pre><code${cls}>${rendered}</code></pre></div>`
}

function renderCodespan(codeText) {
    const text = String(codeText ?? ''), trimmed = text.trim(), fm = trimmed.match(FILE_PATH)
    if (fm) return `<button type="button" class="md-file" data-act="open-file" data-arg="${esc(fm[1])}"><code>${esc(trimmed)}</code></button>`
    const local = localPdfPath(trimmed)
    if (local) return localPathButton(local, `<code>${esc(trimmed)}</code>`)
    return `<code>${esc(text)}</code>`
}

function decodeCodespanToken(token) {
    if (typeof token === 'string') return unescBasic(token)
    return unescBasic(token && token.text != null ? token.text : '')
}

const markedInstance = new Marked({
    gfm: true,
    breaks: false,
    hooks: {
        emStrongMask: maskMathForEmStrong,
    },
    extensions: [mathBlockExtension, mathInlineExtension],
    renderer: {
        code(token) { return renderCodeBlock(typeof token === 'string' ? token : (token.text || ''), typeof token === 'string' ? '' : (token.lang || '')) },
        codespan(token) { return renderCodespan(decodeCodespanToken(token)) },
        table(token) {
            const header = `<tr>${(token.header || []).map((cell) => `<th${cell.align ? ` style="text-align:${cell.align}"` : ''}>${this.parser.parseInline(cell.tokens || [])}</th>`).join('')}</tr>`
            const rows = (token.rows || []).map((row) => `<tr>${row.map((cell) => `<td${cell.align ? ` style="text-align:${cell.align}"` : ''}>${this.parser.parseInline(cell.tokens || [])}</td>`).join('')}</tr>`).join('')
            return `<div class="tbl"><table><thead>${header}</thead><tbody>${rows}</tbody></table></div>`
        },
        link(token) {
            const href = String((token && token.href) || '')
            const local = localPdfPath(href, true)
            if (local) return localPathButton(local, esc(unescBasic(token.text || href)))
            const text = this.parser.parseInline(token.tokens || [])
            if (!SAFE_HREF.test(href)) return text
            return `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer">${text}</a>`
        },
        html() { return '' },
    },
})

function sanitizeHtml(html, purifyLib) {
    const lib = purifyLib || DOMPurify
    if (lib && lib.isSupported && typeof lib.sanitize === 'function') return lib.sanitize(html, PURIFY_CONFIG)
    return html
}

export function renderMarkdown(raw, opts = {}) {
    const src = String(raw ?? '').replace(/\r\n?/g, '\n')
    const prevKatex = activeKatex
    activeKatex = opts.katex || null
    let parsed
    try {
        parsed = String(markedInstance.parse(src) || '')
    } finally {
        activeKatex = prevKatex
    }
    return sanitizeHtml(parsed, opts.purify)
}

export const markdown = renderMarkdown
