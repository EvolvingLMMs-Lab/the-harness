import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import test from 'node:test'

// Minimal DOM implementation for testing thread.draw() in Node without external deps.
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

function matchesSelector(el, selector) {
    const parts = selector.trim().split(/\s+/)
    if (!matchesCompound(el, parts[parts.length - 1])) return false
    let cur = el.parentElement
    for (let i = parts.length - 2; i >= 0; i--) {
        while (cur && !matchesCompound(cur, parts[i])) cur = cur.parentElement
        if (!cur) return false
        cur = cur.parentElement
    }
    return true
}

class MockElement {
    constructor(tagName, attrs = new Map()) {
        this.tagName = tagName.toUpperCase()
        this._attrs = attrs
        this.children = []
        this.parentElement = null
        this._text = ''
        this.dataset = {}
        this.classList = new MockClassList(this)
        this.scrollTop = 0
        this.scrollHeight = 100
        this.clientHeight = 100
        for (const [k, v] of attrs.entries()) {
            if (k.startsWith('data-')) {
                const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase())
                this.dataset[camel] = v
            }
        }
    }
    getAttribute(name) { const v = this._attrs.get(name.toLowerCase()); return v === undefined ? null : v }
    hasAttribute(name) { return this._attrs.has(name.toLowerCase()) }
    setAttribute(name, val) { this._attrs.set(name.toLowerCase(), String(val)) }
    removeAttribute(name) { this._attrs.delete(name.toLowerCase()) }
    get className() { return this.getAttribute('class') || '' }
    set className(v) { this.setAttribute('class', v) }
    get outerHTML() { return `<${this.tagName}${[...this._attrs].map(([k, v]) => ` ${k}="${v}"`).join('')}>${this.innerHTML}</${this.tagName}>` }
    get innerHTML() { return this._text + this.children.map((c) => c.outerHTML).join('') }
    isEqualNode(other) { return this.outerHTML === other.outerHTML }
    get open() { return this._attrs.has('open') }
    set open(v) { if (v) this._attrs.set('open', ''); else this._attrs.delete('open') }
    get firstElementChild() { return this.children[0] || null }
    get lastElementChild() { return this.children[this.children.length - 1] || null }
    get nextElementSibling() {
        if (!this.parentElement) return null
        const idx = this.parentElement.children.indexOf(this)
        return idx >= 0 ? (this.parentElement.children[idx + 1] || null) : null
    }
    get textContent() { return this._text + this.children.map((c) => c.textContent).join('') }
    set textContent(v) { this._text = String(v ?? ''); this.children = [] }
    set innerHTML(html) {
        this.children = []
        this._text = ''
        if (html) this.insertAdjacentHTML('beforeend', html)
    }
    appendChild(child) {
        child.parentElement = this
        this.children.push(child)
        return child
    }
    append(child) { this.appendChild(child) }
    insertBefore(child, before) {
        child.parentElement = this
        this.children.splice(before ? this.children.indexOf(before) : this.children.length, 0, child)
    }
    replaceChild(next, old) {
        next.parentElement = this
        this.children.splice(this.children.indexOf(old), 1, next)
        old.parentElement = null
    }
    remove() {
        if (!this.parentElement) return
        const i = this.parentElement.children.indexOf(this)
        if (i >= 0) this.parentElement.children.splice(i, 1)
        this.parentElement = null
    }
    insertAdjacentHTML(position, html) {
        assert.equal(position, 'beforeend')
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
                const el = new MockElement(tag, parseAttrs(attrRaw))
                stack[stack.length - 1].appendChild(el)
                if (!selfClose) stack.push(el)
            }
        }
    }
    matches(sel) { return matchesSelector(this, sel) }
    querySelectorAll(sel) {
        const out = []
        const walk = (node) => {
            for (const c of node.children) {
                if (matchesSelector(c, sel)) out.push(c)
                walk(c)
            }
        }
        walk(this)
        return out
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null }
    focus() {}
}

const feed = new MockElement('div')
feed.setAttribute('class', 'pg-feed')

globalThis.location = { search: '' }
globalThis.document = {
    documentElement: { lang: 'en' },
    compatMode: 'CSS1Compat',
    activeElement: null,
    body: new MockElement('body'),
    querySelector(sel) {
        if (sel === '.pg-feed') return feed
        return null
    },
    querySelectorAll() { return [] },
    createElement: () => { const content = new MockElement('div'); return { content, set innerHTML(html) { content.innerHTML = html } } },
}

const { draw } = await import('./thread.js')
const { setLanguage } = await import('./i18n.js')
setLanguage('en')

function makeApp({ chat = 'main', records = [], pending = [], waiting = [], live = null, busy = false, life = {}, hasMore = false, meta = {} } = {}) {
    return {
        identity: { id: 'default', name: 'Nova' }, chat, view: 'chat', chats: [], meta: { [chat]: meta },
        records: { [chat]: records }, pending: pending.length ? { [chat]: pending } : {}, waiting: { [chat]: waiting }, handoff: {}, works: new Map(), opened: new Map(),
        loaded: { [chat]: true }, hasMore: { [chat]: hasMore }, problems: {}, live: { [chat]: live },
        life, busy: () => busy, isStopping: () => false,
    }
}
const said = (seq, event = 'reply', text = `m${seq}`) => ({ seq, id: `/App/Chat/you/${seq}`, event, text, time: 1000 + seq })

test('a row that did not change stays the same element, and only a new one is added', () => {
    const app = makeApp({ records: [said(1, 'user'), said(2)] })
    draw(app)
    const [first, second] = feed.children
    app.records.main = [...app.records.main, said(3)]
    draw(app)
    assert.equal(feed.children.length, 3)
    assert.equal(feed.children[0], first)
    assert.equal(feed.children[1], second)
})

test('what it does now changes in place while its wake goes on, and goes away after it', () => {
    const app = makeApp({ chat: 'live', records: [said(1, 'user')], busy: true, live: { since: 100, step: { path: '/App/chat', program: 'read' } } })
    draw(app)
    const row = feed.querySelector('.think')
    assert.match(row.textContent, /Read messages/)
    app.live.live = { since: 100, step: { path: '/Agent', program: 'move', arguments: { step: 'App' } } }
    draw(app)
    assert.equal(feed.querySelector('.think'), row)
    assert.match(row.textContent, /Go to App/)
    app.busy = () => false
    app.records.live = [...app.records.live, said(2)]
    draw(app)
    assert.equal(feed.querySelector('.think'), null)
})

test('while it goes on, what it did stays as it is and the last row turns; once it is over it closes, unless the person opened it', () => {
    const step = (at, more = {}) => ({ step: `7.${at}`, path: '/notes.md', program: 'read', files: [{ path: '/w/notes.md', name: 'notes.md' }], state: 'done', lines: 3, ...more })
    const work = (state, steps) => ({ work: 7, time: 1001.5, ended: state === 'in progress' ? null : 1009, state, steps })
    const app = makeApp({ chat: 'steps', records: [said(1, 'user')], busy: true, live: { since: 1001, work: 7 } })
    app.works.set('steps', [work('in progress', [step(0)])])
    draw(app)
    const row = feed.querySelector('[data-work="7"]'), first = feed.querySelector('[data-step="7.0"]'), turning = feed.querySelector('[data-now]')
    assert.equal(feed.querySelectorAll('[data-now]').length, 1)
    assert.equal(turning.parentElement.parentElement, row)
    app.works.set('steps', [work('in progress', [step(0), step(1), step(2, { state: 'in progress', time: 1003 })])])
    app.live.steps = { since: 1001, work: 7, step: step(2, { state: 'in progress', time: 1003 }) }
    draw(app)
    assert.equal(feed.querySelector('[data-work="7"]'), row)
    assert.equal(feed.querySelector('[data-step="7.0"]'), first)
    assert.equal(feed.querySelector('[data-now]'), turning)
    assert.match(turning.textContent, /Read notes\.md/)
    assert.deepEqual(row.querySelector('.work-steps').children.map((el) => el.dataset.step || 'now'), ['7.0', '7.1', 'now'])
    app.records.steps.push(said(2)) // it said something meanwhile, so what it does now is after that
    draw(app)
    assert.equal(feed.children.at(-1).hasAttribute('data-now'), true)
    assert.equal(feed.querySelectorAll('[data-now]').length, 1)
    app.busy = () => false
    app.live.steps = null
    app.works.set('steps', [work('done', [step(0), step(1), step(2)])])
    draw(app)
    assert.equal(row.querySelector('.work-steps'), null)
    assert.match(row.textContent, /Worked for 7\.5s · Read 3/)
    app.opened.set('steps', new Map([['work 7', true]]))
    draw(app)
    assert.equal(row.querySelector('.work-steps').children.length, 3)
})

test('older messages are put before those that are shown, which stay', () => {
    const app = makeApp({ chat: 'long', records: [said(5), said(6)], hasMore: true })
    draw(app)
    assert.equal(feed.children.length, 3)
    const kept = feed.children[1]
    app.records.long = [said(3), said(4), ...app.records.long]
    app.hasMore.long = false
    draw(app, { anchorPrepend: true })
    assert.equal(feed.children.length, 4)
    assert.equal(feed.children[2], kept)
})

test('what waits is shown after what was said, with nothing to press on it, and why it waits', () => {
    draw(makeApp({ chat: 'main', records: [said(1)], waiting: [{ id: 'w1', text: 'later', queued: 5000, files: [] }], life: { state: 'paused' } }))
    const wait = feed.querySelector('[data-waiting]')
    assert.match(wait.textContent, /later/)
    assert.match(wait.textContent, /Waiting/)
    assert.equal(wait.querySelectorAll('button').length, 0)
    assert.match(feed.children.at(-1).textContent, /Identity paused/)
})

test('a branch says why the agent takes nothing as the main conversation does, and where it is from', () => {
    draw(makeApp({ chat: 'c-1', records: [said(1), said(2, 'user')], life: { state: 'paused' }, meta: { kind: 'branch', branched: { chat: 'main', seq: 1, after: 1 } } }))
    assert.match(feed.children[1].textContent, /Branched from Main/)
    assert.match(feed.children.at(-1).textContent, /Identity paused/)
})

test('a conversation on a connected platform does not say why the agent takes nothing', () => {
    draw(makeApp({ chat: 'qq/1', records: [said(1)], life: { state: 'paused' } }))
    assert.equal(feed.querySelector('.card'), null)
})

test('CSS centers .pg-latest with .pg-feed and .pg-composer-dock when .pg-ov-float is visible and resets at <=1039px', () => {
    const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8')
    const tokens = readFileSync(new URL('../tokens.css', import.meta.url), 'utf8')
    assert.match(tokens, /--chat-pad-x:\s*24px;/)
    assert.match(tokens, /--overview-width:\s*284px;/)

    const baseIdx = css.search(/\.pg-latest\s*\{[^}]*left:\s*50%;[^}]*transform:\s*translateX\(-50%\);/)
    assert.ok(baseIdx >= 0, 'expected base .pg-latest centering rule in app.css')

    const wideRe = /\.pg-chatarea:has\(\s*>\s*\.pg-ov-float:not\(\[hidden\]\)\s*\)\s+\.pg-latest\s*\{\s*left:\s*calc\(50%\s*-\s*\(var\(--overview-width,\s*284px\)\s*\+\s*32px\s*-\s*var\(--chat-pad-x(?:,\s*24px)?\)\)\s*\/\s*2\);?\s*\}/
    const wideIdx = css.search(wideRe)
    assert.ok(wideIdx > baseIdx, 'expected wide-viewport .pg-latest centering override after base .pg-latest rule')

    const mediaIdx = css.indexOf('@media (max-width: 1039px)')
    assert.ok(mediaIdx > wideIdx, 'expected @media (max-width: 1039px) after wide-viewport .pg-latest override')
    const resetRe = /\.pg-chatarea:has\(\s*>\s*\.pg-ov-float:not\(\[hidden\]\)\s*\)\s+\.pg-latest\s*\{\s*left:\s*50%;?\s*\}/
    assert.ok(resetRe.test(css.slice(mediaIdx)), 'expected @media (max-width: 1039px) to reset .pg-latest left to 50%')
})

test('CSS disables rise animation on .pe.pe-user-wrap and reserves .msg-foot height', () => {
    const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8')
    assert.match(css, /\.pe\.still[^{]*\.pe\.pe-user-wrap[^{]*\{\s*animation:\s*none;?\s*\}/)
    assert.match(css, /\.msg-foot\s*\{[^}]*min-height:\s*22px/)
})

test('UI JS copy stays free of retired colloquial and telegraphic phrases', () => {
    const jsDir = new URL('./', import.meta.url)
    const walk = (dirUrl) => {
        const out = []
        for (const ent of readdirSync(dirUrl, { withFileTypes: true })) {
            const child = new URL(ent.name + (ent.isDirectory() ? '/' : ''), dirUrl)
            if (ent.isDirectory()) out.push(...walk(child))
            else if (ent.name.endsWith('.js')) out.push(child)
        }
        return out
    }
    const banned = [
        '没有读出来', '读不出来', '没有加载出来', '没有画出来',
        '想过的', '正在想', '不再自己做事', '又自己做事了',
        '它在睡觉', '它现在起不来', '它正在做事', '先问它一个词',
        '没改成', '没存上', '没搜成', '没换成', '没装上', '没更新成',
        '没发出去', '没传上去', '没能停下', '没要到码', '没登录上',
        '重新读一遍', '放一件事到日历上', '反射树', '已完成动作',
    ]
    const hits = []
    for (const fileUrl of walk(jsDir)) {
        const src = readFileSync(fileUrl, 'utf8')
        for (const phrase of banned) {
            if (src.includes(phrase)) hits.push(`${fileUrl.pathname}: ${phrase}`)
        }
    }
    assert.deepEqual(hits, [], `retired UI phrases found:\n${hits.join('\n')}`)
})

test('UI JS user-facing CLI hints use the-harness instead of bare harness', () => {
    const jsDir = new URL('./', import.meta.url)
    const walk = (dirUrl) => {
        const out = []
        for (const ent of readdirSync(dirUrl, { withFileTypes: true })) {
            const child = new URL(ent.name + (ent.isDirectory() ? '/' : ''), dirUrl)
            if (ent.isDirectory()) out.push(...walk(child))
            else if (ent.name.endsWith('.js')) out.push(child)
        }
        return out
    }
    const bareCli = /(?<![a-zA-Z0-9_.-])(?<!the )harness\s+(?:doctor|app|update|install|remove|host|config|status|logs|sessions|setup|model|usage|agent|agents|mcp|channels|skills|calendar|run)\b/
    const hits = []
    for (const fileUrl of walk(jsDir)) {
        const lines = readFileSync(fileUrl, 'utf8').split(/\r?\n/)
        lines.forEach((line, idx) => {
            if (line.trim().startsWith('//')) return
            if (bareCli.test(line)) hits.push(`${fileUrl.pathname}:${idx + 1}: ${line.trim()}`)
        })
    }
    assert.deepEqual(hits, [], `bare harness CLI strings found in UI JS:\n${hits.join('\n')}`)
})
