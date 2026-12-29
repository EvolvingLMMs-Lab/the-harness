// Pure per-chat workbench tab state machine (zero DOM dependencies).
// Supports multi-instance browser/file/artifact tabs alongside singleton tools (files, changes, space)
// while preserving open tabs when returning to Overview (activeId === null).

export function normalizeTabPath(relPath) {
    return String(relPath || '').replace(/^\.\//, '').replace(/\\/g, '/').trim()
}

export function fileTabLabel(relPath) {
    const clean = normalizeTabPath(relPath)
    if (!clean) return ''
    const parts = clean.split('/').filter(Boolean)
    return parts[parts.length - 1] || clean
}

export function browserHostLabel(rawUrl) {
    const raw = String(rawUrl || '').trim()
    if (!raw) return ''
    try {
        const u = new URL(/^[a-z]+:\/\//i.test(raw) ? raw : `https://${raw}`)
        const host = u.hostname.replace(/^www\./i, '')
        return u.port ? `${host}:${u.port}` : (host || raw)
    } catch {
        return raw
    }
}

export function createBrowserData(url = '', mode = 'preview') {
    const clean = String(url || '').trim()
    return {
        mode: mode === 'agent' ? 'agent' : 'preview',
        url: clean,
        title: '',
        history: clean ? [clean] : [],
        index: clean ? 0 : -1,
        nonce: 0,
    }
}

export function tabIdForSpec(spec) {
    if (!spec || !spec.kind) return ''
    if (spec.kind === 'file') return `file:${normalizeTabPath(spec.path)}`
    if (spec.kind === 'artifact') return `artifact:${String(spec.name || '').trim()}`
    if (spec.kind === 'space') {
        const p = String(spec.place || '').trim()
        return p ? `space:${p}` : 'space'
    }
    if (spec.kind === 'files' || spec.kind === 'changes' || spec.kind === 'timeline') return spec.kind
    return ''
}

export function createTabStore() {
    const chats = new Map() // chat -> { activeId: string|null, items: Tab[] }
    let browserSeq = 0
    let newTabSeq = 0

    const ensure = (chat) => {
        const key = String(chat || '')
        if (!chats.has(key)) chats.set(key, { activeId: null, items: [] })
        return chats.get(key)
    }

    const getChat = (chat) => ensure(chat)

    const findTab = (chat, id) => {
        if (!id) return null
        return ensure(chat).items.find((t) => t.id === id) || null
    }

    const activeTab = (chat) => {
        const st = ensure(chat)
        if (!st.activeId) return null
        return st.items.find((t) => t.id === st.activeId) || null
    }

    const findTabAcrossChats = (id) => {
        if (!id) return null
        for (const [chat, st] of chats.entries()) {
            const tab = st.items.find((t) => t.id === id)
            if (tab) return { chat, tab }
        }
        return null
    }

    const openTab = (chat, spec = {}) => {
        const st = ensure(chat)
        const kind = spec.kind || 'newtab'

        if (kind === 'newtab') {
            const tab = { id: `nt_${++newTabSeq}`, kind: 'newtab', data: {} }
            st.items.push(tab)
            st.activeId = tab.id
            return { tab, created: true }
        }

        const cur = activeTab(chat)
        const replaceIdx = (cur && cur.kind === 'newtab' && spec.replaceActiveNewTab !== false)
            ? st.items.indexOf(cur)
            : -1

        if (kind === 'browser') {
            const url = String(spec.url || '').trim()
            if (replaceIdx < 0 && spec.reuseExisting && !url) {
                if (cur && cur.kind === 'browser') return { tab: cur, created: false }
                const existing = [...st.items].reverse().find((t) => t.kind === 'browser')
                if (existing) {
                    st.activeId = existing.id
                    return { tab: existing, created: false }
                }
            }
            if (replaceIdx < 0 && spec.reuseBlank && url) {
                const blank = (cur && cur.kind === 'browser' && !cur.data.url && cur.data.mode === 'preview')
                    ? cur
                    : st.items.find((t) => t.kind === 'browser' && !t.data.url && t.data.mode === 'preview')
                if (blank) {
                    blank.data.mode = 'preview'
                    blank.data.url = url
                    blank.data.history = [url]
                    blank.data.index = 0
                    blank.data.nonce++
                    st.activeId = blank.id
                    return { tab: blank, created: false }
                }
            }
            const id = `br_${++browserSeq}`
            const tab = {
                id,
                kind: 'browser',
                data: createBrowserData(url, spec.mode),
            }
            if (replaceIdx >= 0) st.items.splice(replaceIdx, 1, tab)
            else st.items.push(tab)
            st.activeId = tab.id
            return { tab, created: true }
        }

        const id = tabIdForSpec(spec)
        if (!id) return { tab: null, created: false }
        const existing = st.items.find((t) => t.id === id)
        if (existing) {
            if (kind === 'file') {
                if (spec.targetLine !== undefined) existing.data.targetLine = spec.targetLine
                if (spec.viewing !== undefined) existing.data.viewing = spec.viewing
            } else if (kind === 'artifact' && spec.viewing !== undefined) {
                existing.data.viewing = spec.viewing
            } else if (kind === 'space' && spec.place !== undefined) {
                existing.data.place = spec.place
            }
            if (replaceIdx >= 0) st.items.splice(replaceIdx, 1)
            st.activeId = existing.id
            return { tab: existing, created: false }
        }

        let data = {}
        if (kind === 'file') {
            data = {
                path: normalizeTabPath(spec.path),
                viewing: spec.viewing || null,
                targetLine: spec.targetLine ?? null,
            }
        } else if (kind === 'artifact') {
            data = {
                name: String(spec.name || '').trim(),
                viewing: spec.viewing || null,
            }
        } else if (kind === 'space') {
            data = { place: spec.place || null }
        }

        const tab = { id, kind, data }
        if (replaceIdx >= 0) st.items.splice(replaceIdx, 1, tab)
        else st.items.push(tab)
        st.activeId = tab.id
        return { tab, created: true }
    }

    const activate = (chat, id) => {
        const st = ensure(chat)
        if (id == null || id === 'home' || id === 'overview') {
            st.activeId = null
            return null
        }
        const hit = st.items.find((t) => t.id === id) || null
        if (hit) st.activeId = hit.id
        return hit
    }

    const closeTab = (chat, id) => {
        const st = ensure(chat)
        const idx = st.items.findIndex((t) => t.id === id)
        if (idx < 0) return { closed: null, nextActiveId: st.activeId }
        const [closed] = st.items.splice(idx, 1)
        if (st.activeId === id) {
            if (st.items.length === 0) st.activeId = null
            else st.activeId = st.items[Math.min(idx, st.items.length - 1)].id
        }
        return { closed, nextActiveId: st.activeId }
    }

    const closeOtherTabs = (chat, keepId) => {
        const st = ensure(chat)
        const keep = st.items.find((t) => t.id === keepId) || null
        if (!keep) return { closed: [], nextActiveId: st.activeId }
        const closed = st.items.filter((t) => t.id !== keepId)
        st.items = [keep]
        st.activeId = keep.id
        return { closed, nextActiveId: keep.id }
    }

    const closeAllTabs = (chat) => {
        const st = ensure(chat)
        const closed = [...st.items]
        st.items = []
        st.activeId = null
        return { closed, nextActiveId: null }
    }

    return {
        getChat,
        findTab,
        activeTab,
        findTabAcrossChats,
        openTab,
        activate,
        closeTab,
        closeOtherTabs,
        closeAllTabs,
    }
}
