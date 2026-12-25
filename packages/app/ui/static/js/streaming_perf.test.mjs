import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const VOID_TAGS = new Set(['AREA', 'BASE', 'BR', 'COL', 'EMBED', 'HR', 'IMG', 'INPUT', 'LINK', 'META', 'PARAM', 'SOURCE', 'TRACK', 'WBR'])

class MockClassList {
    constructor(el) { this.el = el }
    _list() { return (this.el.getAttribute('class') || '').split(/\s+/).filter(Boolean) }
    contains(c) { return this._list().includes(c) }
    add(...cs) {
        const s = new Set(this._list())
        for (const c of cs) if (c) s.add(c)
        this.el.setAttribute('class', [...s].join(' '))
    }
    toggle(c, force) {
        const has = this.contains(c)
        const want = force === undefined ? !has : !!force
        const s = new Set(this._list())
        if (want) s.add(c); else s.delete(c)
        this.el.setAttribute('class', [...s].join(' '))
        return want
    }
}

function parseAttrs(raw) {
    const attrs = new Map()
    const re = /([:@\w-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g
    let m
    while ((m = re.exec(raw))) {
        const name = m[1].toLowerCase()
        const val = m[2] ?? m[3] ?? m[4] ?? ''
        attrs.set(name, val)
    }
    return attrs
}

function matchesCompound(el, compound) {
    let rest = compound
    const tagMatch = rest.match(/^[a-zA-Z][\w-]*/)
    if (tagMatch) {
        if (el.tagName !== tagMatch[0].toUpperCase()) return false
        rest = rest.slice(tagMatch[0].length)
    }
    const tokenRe = /(\.[a-zA-Z0-9_-]+|\[[^\]]+\])/g
    let m
    while ((m = tokenRe.exec(rest))) {
        const tok = m[1]
        if (tok.startsWith('.')) {
            if (!el.classList.contains(tok.slice(1))) return false
        } else {
            const inner = tok.slice(1, -1)
            const eq = inner.indexOf('=')
            if (eq < 0) {
                if (!el.hasAttribute(inner.toLowerCase())) return false
            } else {
                const k = inner.slice(0, eq).trim().toLowerCase()
                const v = inner.slice(eq + 1).trim().replace(/^["']|["']$/g, '')
                if (el.getAttribute(k) !== v) return false
            }
        }
    }
    return true
}

class MockEl {
    constructor(tagName, attrs = new Map()) {
        this.tagName = tagName.toUpperCase()
        this._attrs = attrs
        this.children = []
        this.parentElement = null
        this._text = ''
        this._rawInner = ''
        this.classList = new MockClassList(this)
    }
    getAttribute(name) { const v = this._attrs.get(name.toLowerCase()); return v === undefined ? null : v }
    hasAttribute(name) { return this._attrs.has(name.toLowerCase()) }
    setAttribute(name, val) { this._attrs.set(name.toLowerCase(), String(val)) }
    removeAttribute(name) { this._attrs.delete(name.toLowerCase()) }
    get open() { return this._attrs.has('open') }
    set open(v) { if (v) this._attrs.set('open', ''); else this._attrs.delete('open') }
    get firstElementChild() { return this.children[0] || null }
    get lastElementChild() { return this.children[this.children.length - 1] || null }
    get textContent() { return this._text + this.children.map((c) => c.textContent).join('') }
    set textContent(v) { this._text = String(v ?? ''); this.children = []; this._rawInner = this._text }
    get innerHTML() { return this._rawInner || this._serializeChildren() }
    set innerHTML(html) {
        this.children = []
        this._text = ''
        this._rawInner = String(html || '')
        if (html) this._parseInto(this._rawInner)
    }
    get outerHTML() {
        const attrs = [...this._attrs.entries()].map(([k, v]) => (v === '' ? ` ${k}` : ` ${k}="${v}"`)).join('')
        const tag = this.tagName.toLowerCase()
        return `<${tag}${attrs}>${this.innerHTML}</${tag}>`
    }
    _serializeChildren() {
        return this._text + this.children.map((c) => c.outerHTML).join('')
    }
    _parseInto(html) {
        const stack = [this]
        const tagRe = /<!--[\s\S]*?-->|<(\/)?([a-zA-Z][\w-]*)([^>]*?)(\/)?>|([^<]+)/g
        let m
        while ((m = tagRe.exec(html))) {
            if (m[5] !== undefined) {
                stack[stack.length - 1]._text += m[5]
                continue
            }
            if (!m[2]) continue
            const closing = !!m[1]
            const tag = m[2].toUpperCase()
            const attrRaw = m[3] || ''
            const selfClose = !!m[4] || VOID_TAGS.has(tag)
            if (closing) {
                for (let i = stack.length - 1; i > 0; i--) {
                    if (stack[i].tagName === tag) { stack.length = i; break }
                }
            } else {
                const el = new MockEl(tag, parseAttrs(attrRaw))
                stack[stack.length - 1].appendChild(el)
                if (!selfClose) stack.push(el)
            }
        }
    }
    appendChild(child) {
        if (child.parentElement) child.remove()
        child.parentElement = this
        this.children.push(child)
        this._rawInner = ''
        return child
    }
    insertBefore(child, ref) {
        if (!ref) return this.appendChild(child)
        if (child.parentElement) child.remove()
        const idx = this.children.indexOf(ref)
        child.parentElement = this
        if (idx < 0) this.children.push(child)
        else this.children.splice(idx, 0, child)
        this._rawInner = ''
        return child
    }
    replaceChild(next, cur) {
        const idx = this.children.indexOf(cur)
        assert.ok(idx >= 0, 'replaceChild target must be a child')
        cur.parentElement = null
        next.parentElement = this
        this.children[idx] = next
        this._rawInner = ''
        return cur
    }
    remove() {
        if (!this.parentElement) return
        const idx = this.parentElement.children.indexOf(this)
        if (idx >= 0) this.parentElement.children.splice(idx, 1)
        this.parentElement._rawInner = ''
        this.parentElement = null
    }
    querySelectorAll(sel) {
        const trimmed = sel.trim()
        if (trimmed.startsWith(':scope > ')) {
            const compound = trimmed.slice(':scope > '.length).trim()
            return this.children.filter((c) => matchesCompound(c, compound))
        }
        const out = []
        const parts = trimmed.split(/\s*,\s*/)
        const walk = (node) => {
            for (const c of node.children) {
                for (const part of parts) {
                    if (part.includes(' > ')) {
                        const [pSel, cSel] = part.split(' > ')
                        if (matchesCompound(c, cSel.trim()) && c.parentElement && matchesCompound(c.parentElement, pSel.trim())) {
                            out.push(c)
                            break
                        }
                    } else if (matchesCompound(c, part)) {
                        out.push(c)
                        break
                    }
                }
                walk(c)
            }
        }
        walk(this)
        return out
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null }
}

globalThis.location = { search: '' }
globalThis.document = {
    documentElement: { lang: 'en' },
    compatMode: 'CSS1Compat',
    createElement(tag) {
        const el = new MockEl(tag)
        if (tag.toLowerCase() === 'template') {
            return {
                set innerHTML(html) {
                    el.innerHTML = html
                    this.content = { firstElementChild: el.children[0] || null }
                },
            }
        }
        return el
    },
    querySelector() { return null },
    querySelectorAll() { return [] },
}

const { renderMarkdown, clearMarkdownCache } = await import('./markdown.js')
const { renderFeed } = await import('./chat.js')

test('renderMarkdown LRU cache avoids re-running KaTeX for historical replies and never evicts them while the feed is drawn again', () => {
    clearMarkdownCache()
    let katexCalls = 0
    const prevKatex = globalThis.katex
    globalThis.katex = {
        renderToString(tex) {
            katexCalls += 1
            return `<span class="katex-mock">${tex}</span>`
        },
    }
    try {
        const settledRecords = [
            { seq: 1, event: 'user', text: 'prove it' },
            { seq: 2, event: 'reply', text: 'Theorem: $\\alpha + \\beta = \\gamma$ and $$\\sum_{i=1}^n x_i$$' },
            { seq: 3, event: 'reply', text: 'Corollary: $\\lambda^* \\in [0, 1]$' },
        ]
        const ctx = { name: 'Neon', identity: 'neon', chat: 'c1', busy: true, live: { step: { label: '/App/Chat read' }, since: 1 } }
        renderFeed(settledRecords, ctx)
        assert.equal(katexCalls, 3)
        for (let i = 1; i <= 300; i++) renderFeed(settledRecords, { ...ctx, live: { step: { label: `step ${i}` }, since: 1 } })
        assert.equal(katexCalls, 3)

        // Language switch invalidates cache key cleanly so code-block labels stay localized.
        document.documentElement.lang = 'en'
        const enCode = renderMarkdown('```js\nconst x = 1\n```')
        assert.match(enCode, />Copy</)
        document.documentElement.lang = 'zh-CN'
        const zhCode = renderMarkdown('```js\nconst x = 1\n```')
        assert.match(zhCode, />复制</)
    } finally {
        document.documentElement.lang = 'en'
        globalThis.katex = prevKatex
        clearMarkdownCache()
    }
})

test('app.js coalesces pure-live SSE stream draws and flushes record or busy changes immediately', () => {
    const appPath = fileURLToPath(new URL('./app.js', import.meta.url))
    const src = readFileSync(appPath, 'utf8')
    assert.match(src, /if \(fromStream && !initial && !addedRecords && wasBusy === nowBusy\)\s*\{\s*scheduleStreamDraw\(epoch, id, chat\)/)
    assert.match(src, /function scheduleStreamDraw\(/)
    assert.match(src, /requestAnimationFrame\(flush\)/)
    assert.match(src, /function drawChat\(opts = \{\}\)\s*\{\s*cancelStreamDraw\(\)/)
})
