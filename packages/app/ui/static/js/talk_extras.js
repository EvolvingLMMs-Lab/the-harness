// What the messages page sends besides words: emojis, searchable/favorite stickers, waves, and forwarded messages.
import { stickers as stickersApi } from './api.js'
import { esc, tt } from './i18n.js'
import { dialog, closeDialog, el, menu, overlayHost, dismissWithExit, toast } from './ui.js'
import { icon } from './icons.js'

const EMOJI = [
    '😀','😄','😂','🥹','😅','🤔','😮','🥳','🤗',
    '😍','😎','😭','🙏','👍','👏','🙌','🤝','👌',
    '🎉','🔥','✨','❤️','💯','☕','🍀','🌙','👀',
]
export const REACTIONS = ['👍','❤️','😂','😮','🎉']
const PREFIX = 'sticker-'
const TAB_KEY = 'harness.tk.express.tab'
export const isSticker = file => !!file && String(file.name || '').startsWith(PREFIX) && /\.(?:webp|png|gif|jpe?g)$/i.test(file.name)

// A wave is a message of its own, so the partner reads it like any other; the page shows it as a line.
// The second is what it said before, in conversations that hold it.
const WAVES = ['👋 向你挥了挥手', '👋 拍了拍你']
export const WAVE = WAVES[0]
export const isWave = m => WAVES.includes(m.text)

const base64 = blob => new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result || '').split(',')[1] || '')
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(blob)
})
export const filePayload = async file => ({ name: file.name, type: file.type, data: await base64(file) })

export async function saveImageUrlAsSticker(src, filename = 'sticker.png', title = '') {
    if (!src) return null
    try {
        const resp = await fetch(src, { credentials: 'same-origin' })
        if (!resp.ok) throw new Error(tt('图片读取失败', 'Failed to read image'))
        const blob = await resp.blob()
        const data = await base64(blob)
        const r = await stickersApi.upload({ data, filename, title, source: 'saved' })
        if (!r?.ok || !r.data?.sticker) {
            toast(r?.error || tt('添加表情失败', 'Failed to save sticker'), { error: true })
            return null
        }
        toast(tt('已添加到表情', 'Added to stickers'))
        return r.data.sticker
    } catch (err) {
        toast(String(err?.message || tt('添加表情失败', 'Failed to save sticker')), { error: true })
        return null
    }
}

function readSavedTab() {
    try {
        return sessionStorage.getItem(TAB_KEY) === 'stickers' ? 'stickers' : 'emoji'
    } catch {
        return 'emoji'
    }
}

function writeSavedTab(tab) {
    try { sessionStorage.setItem(TAB_KEY, tab) } catch { /* ignore */ }
}

let closePanel = null
export function pickExpression(anchor, { stickers, onEmoji, onSticker }) {
    if (closePanel) return closePanel()
    const panel = el('div', 'menu tk-express' + (stickers ? ' has-stickers' : ''))
    panel.setAttribute('role', 'dialog')
    panel.setAttribute('aria-label', tt('表情', 'Expressions'))

    let activeTab = stickers ? readSavedTab() : 'emoji'
    let savedList = []
    let savedLoaded = false
    let remoteList = []
    let localMatches = []
    let searchQuery = ''
    let searching = false
    let searchError = ''
    let searchTimer = null
    let searchCtrl = null
    let busy = false

    const emojiMarkup = () =>
        `<div class="tk-emoji" role="group" aria-label="${esc(tt('常用表情', 'Emoji list'))}">${EMOJI.map(e => `<button type="button" data-emoji="${e}" aria-label="${esc(e)}">${e}</button>`).join('')}</div>`

    if (!stickers) {
        panel.innerHTML = emojiMarkup()
    } else {
        panel.innerHTML = `
          <div class="tk-exp-tabs" role="tablist" aria-label="${esc(tt('表情分类', 'Expression tabs'))}">
            <button type="button" role="tab" data-exp-tab="emoji" aria-selected="${activeTab === 'emoji'}">${esc(tt('表情', 'Emoji'))}</button>
            <button type="button" role="tab" data-exp-tab="stickers" aria-selected="${activeTab === 'stickers'}">${esc(tt('表情包', 'Stickers'))}</button>
          </div>
          <div class="tk-exp-pane" data-exp-pane="emoji"${activeTab !== 'emoji' ? ' hidden' : ''}>${emojiMarkup()}</div>
          <div class="tk-exp-pane tk-exp-stk-pane" data-exp-pane="stickers"${activeTab !== 'stickers' ? ' hidden' : ''}>
            <div class="tk-exp-bar">
              <div class="tk-exp-search-wrap">
                <span class="tk-exp-search-ic" aria-hidden="true">${icon('search', 14)}</span>
                <input type="search" class="tk-exp-search" placeholder="${esc(tt('搜索表情包…', 'Search stickers…'))}" aria-label="${esc(tt('搜索表情包', 'Search stickers'))}">
                <button type="button" class="tk-exp-clear" data-exp="clear" aria-label="${esc(tt('清除搜索', 'Clear search'))}" hidden>${icon('close', 12)}</button>
              </div>
              <button type="button" class="tk-exp-add" data-exp="upload" aria-label="${esc(tt('添加本地表情', 'Add local sticker'))}" data-tip="${esc(tt('添加本地表情', 'Add local sticker'))}">${icon('plus', 15)}</button>
              <input type="file" class="tk-exp-file" accept="image/png,image/jpeg,image/gif,image/webp" hidden>
            </div>
            <div class="tk-exp-body"></div>
          </div>`
    }

    ;(overlayHost() || document.body).append(panel)

    const positionPanel = () => {
        const at = anchor.getBoundingClientRect()
        const left = Math.max(8, Math.min(innerWidth - panel.offsetWidth - 8, at.left))
        const bottom = Math.max(8, innerHeight - at.top + 6)
        panel.style.left = left + 'px'
        panel.style.bottom = bottom + 'px'
    }
    positionPanel()

    const bodyEl = panel.querySelector('.tk-exp-body')
    const searchInput = panel.querySelector('.tk-exp-search')
    const clearBtn = panel.querySelector('.tk-exp-clear')
    const fileInput = panel.querySelector('.tk-exp-file')

    if (bodyEl) {
        bodyEl.addEventListener('error', e => {
            const tile = e.target?.closest?.('button[data-remote-idx]')
            if (tile) tile.hidden = true
        }, true)
    }

    const stickerTileHtml = (item, kind, idx) => {
        const label = item.title || (item.tags && item.tags[0]) || tt('表情包', 'Sticker')
        const imgSrc = kind === 'local'
            ? stickersApi.mediaUrl(item.id)
            : stickersApi.withToken(item.preview_url)
        const attrs = kind === 'local'
            ? `data-sticker-id="${esc(item.id)}"`
            : `data-remote-idx="${idx}"`
        const pinMark = kind === 'local' && item.pinned
            ? `<span class="tk-stk-pin" aria-hidden="true">${icon('pin', 10)}</span>`
            : ''
        return `<button type="button" class="tk-stk-tile" ${attrs} aria-label="${esc(label)}" data-tip="${esc(label)}">${pinMark}<img src="${esc(imgSrc)}" alt="" loading="lazy"></button>`
    }

    const renderStickers = () => {
        if (!bodyEl) return
        const q = searchQuery.trim()
        if (clearBtn) clearBtn.hidden = !q
        if (!q) {
            if (!savedLoaded) {
                bodyEl.innerHTML = `<div class="tk-exp-status"><span class="spin" aria-hidden="true"></span><span>${esc(tt('加载中…', 'Loading…'))}</span></div>`
                return
            }
            if (!savedList.length) {
                bodyEl.innerHTML = `<div class="tk-exp-empty">
                  <strong>${esc(tt('还没有收藏表情包', 'No saved stickers yet'))}</strong>
                  <span>${esc(tt('输入关键词搜索（用过自动收藏），或点 + 添加本地图片', 'Search by keyword (sent stickers auto-save), or click + to upload'))}</span>
                </div>`
                return
            }
            bodyEl.innerHTML = `<div class="tk-exp-label">${esc(tt('我的表情', 'Saved & Recent'))}</div>`
                + `<div class="tk-stickers" role="group" aria-label="${esc(tt('我的表情', 'Saved stickers'))}">${savedList.map((it, i) => stickerTileHtml(it, 'local', i)).join('')}</div>`
            return
        }
        let html = ''
        if (localMatches.length) {
            html += `<div class="tk-exp-label">${esc(tt('已收藏', 'Saved'))}</div>`
                + `<div class="tk-stickers" role="group" aria-label="${esc(tt('已收藏表情', 'Saved matches'))}">${localMatches.map((it, i) => stickerTileHtml(it, 'local', i)).join('')}</div>`
        }
        if (searching) {
            html += `<div class="tk-exp-status"><span class="spin" aria-hidden="true"></span><span>${esc(tt('正在搜索表情包…', 'Searching stickers…'))}</span></div>`
        } else if (remoteList.length) {
            html += `<div class="tk-exp-label">${esc(tt('在线表情', 'Online stickers'))}</div>`
                + `<div class="tk-stickers" role="group" aria-label="${esc(tt('在线表情结果', 'Online sticker results'))}">${remoteList.map((it, i) => stickerTileHtml(it, 'remote', i)).join('')}</div>`
        } else if (!localMatches.length) {
            html += `<div class="tk-exp-empty">
              <strong>${esc(searchError ? tt('暂时无法获取在线表情', 'Online sticker search unavailable') : tt('没有找到相关表情包', 'No matching stickers'))}</strong>
              <span>${esc(searchError ? tt('请检查网络后重试，或点 + 添加本地图片', 'Check your network and retry, or click + to upload') : tt('换个关键词试试，如 开心、猫猫、无语、ok', 'Try another keyword, e.g. happy, cat, ok'))}</span>
            </div>`
        }
        bodyEl.innerHTML = html
    }

    const loadSaved = async () => {
        const res = await stickersApi.list()
        if (!panel.isConnected) return
        savedLoaded = true
        savedList = Array.isArray(res?.stickers) ? res.stickers : []
        renderStickers()
    }

    const runSearch = async (rawQ) => {
        const q = String(rawQ || '').trim()
        searchQuery = q
        if (searchCtrl) { try { searchCtrl.abort() } catch { /* ignore */ } searchCtrl = null }
        if (!q) {
            searching = false
            searchError = ''
            remoteList = []
            localMatches = []
            renderStickers()
            return
        }
        // Instant local filter while remote search runs
        const ql = q.toLowerCase()
        localMatches = savedList.filter(it => {
            const hay = `${it.title || ''} ${(it.tags || []).join(' ')}`.toLowerCase()
            return hay.includes(ql)
        })
        searching = true
        searchError = ''
        remoteList = []
        renderStickers()

        const ctrl = new AbortController()
        searchCtrl = ctrl
        const res = await stickersApi.search(q, { limit: 24 }, { signal: ctrl.signal })
        if (ctrl.signal.aborted || !panel.isConnected || searchQuery !== q) return
        searching = false
        if (!res) {
            searchError = 'offline'
            remoteList = []
        } else {
            localMatches = Array.isArray(res.local) ? res.local : localMatches
            remoteList = Array.isArray(res.remote) ? res.remote : []
            searchError = res.error || ''
        }
        renderStickers()
    }

    const switchTab = (tab) => {
        activeTab = tab === 'stickers' ? 'stickers' : 'emoji'
        writeSavedTab(activeTab)
        panel.querySelectorAll('[data-exp-tab]').forEach(b => b.setAttribute('aria-selected', String(b.dataset.expTab === activeTab)))
        panel.querySelectorAll('[data-exp-pane]').forEach(p => { p.hidden = p.dataset.expPane !== activeTab })
        positionPanel()
        if (activeTab === 'stickers') {
            if (!savedLoaded) loadSaved()
            else renderStickers()
            searchInput?.focus({ preventScroll: true })
        }
    }

    if (stickers && activeTab === 'stickers') {
        loadSaved()
        requestAnimationFrame(() => searchInput?.focus({ preventScroll: true }))
    }

    if (searchInput) {
        searchInput.addEventListener('input', () => {
            clearTimeout(searchTimer)
            const val = searchInput.value
            if (!val.trim()) {
                runSearch('')
                return
            }
            searchTimer = setTimeout(() => runSearch(val), 240)
        })
        searchInput.addEventListener('keydown', e => {
            if (e.key === 'Enter') {
                e.preventDefault()
                clearTimeout(searchTimer)
                runSearch(searchInput.value)
            }
        })
    }

    if (fileInput) {
        fileInput.addEventListener('change', async () => {
            const file = fileInput.files?.[0]
            fileInput.value = ''
            if (!file) return
            try {
                const payload = await filePayload(file)
                const r = await stickersApi.upload({ data: payload.data, filename: payload.name, source: 'upload' })
                if (!r?.ok || !r.data?.sticker) {
                    toast(r?.error || tt('添加表情失败', 'Failed to upload sticker'), { error: true })
                    return
                }
                toast(tt('已添加到我的表情', 'Added to stickers'))
                if (searchInput) searchInput.value = ''
                searchQuery = ''
                await loadSaved()
            } catch (err) {
                toast(String(err?.message || tt('添加表情失败', 'Failed to upload sticker')), { error: true })
            }
        })
    }

    panel.addEventListener('contextmenu', e => {
        const tile = e.target.closest('button[data-sticker-id]')
        if (!tile) return
        e.preventDefault()
        e.stopPropagation()
        const sid = tile.dataset.stickerId
        const item = savedList.find(x => x.id === sid) || localMatches.find(x => x.id === sid)
        if (!item) return
        menu(tile, [
            {
                label: item.pinned ? tt('取消置顶', 'Unpin') : tt('置顶', 'Pin'),
                icon: 'pin',
                run: async () => {
                    const r = await stickersApi.pin(sid, !item.pinned)
                    if (r?.ok) await loadSaved()
                },
            },
            {
                label: tt('移除', 'Remove'),
                icon: 'trash',
                danger: true,
                run: async () => {
                    const r = await stickersApi.remove(sid)
                    if (r?.ok) {
                        savedList = savedList.filter(x => x.id !== sid)
                        localMatches = localMatches.filter(x => x.id !== sid)
                        renderStickers()
                    }
                },
            },
        ], { point: { x: e.clientX, y: e.clientY } })
    })

    const outside = e => {
        if (panel.contains(e.target) || anchor.contains(e.target)) return
        if (e.target.closest?.('.menu:not(.tk-express)')) return
        closePanel?.()
    }
    const escape = e => {
        if (e.key !== 'Escape') return
        if (searchInput && document.activeElement === searchInput && searchInput.value) {
            e.preventDefault()
            e.stopPropagation()
            searchInput.value = ''
            runSearch('')
            return
        }
        e.preventDefault()
        e.stopPropagation()
        closePanel?.()
        anchor.focus()
    }
    closePanel = () => {
        closePanel = null
        clearTimeout(searchTimer)
        if (searchCtrl) { try { searchCtrl.abort() } catch { /* ignore */ } searchCtrl = null }
        document.removeEventListener('pointerdown', outside, true)
        document.removeEventListener('keydown', escape, true)
        dismissWithExit(panel, () => panel.remove(), 100)
    }
    document.addEventListener('pointerdown', outside, true)
    document.addEventListener('keydown', escape, true)

    panel.onclick = async e => {
        const tabBtn = e.target.closest('[data-exp-tab]')
        if (tabBtn) { switchTab(tabBtn.dataset.expTab); return }

        const act = e.target.closest('[data-exp]')
        if (act) {
            if (act.dataset.exp === 'clear' && searchInput) {
                searchInput.value = ''
                runSearch('')
                searchInput.focus()
            } else if (act.dataset.exp === 'upload') {
                fileInput?.click()
            }
            return
        }

        const emojiBtn = e.target.closest('button[data-emoji]')
        if (emojiBtn) { onEmoji(emojiBtn.dataset.emoji); return }

        if (busy) return

        const localBtn = e.target.closest('button[data-sticker-id]')
        if (localBtn) {
            const sid = localBtn.dataset.stickerId
            stickersApi.use(sid).catch(() => {})
            closePanel?.()
            onSticker(sid)
            return
        }

        const remoteBtn = e.target.closest('button[data-remote-idx]')
        if (remoteBtn) {
            const hit = remoteList[Number(remoteBtn.dataset.remoteIdx)]
            if (!hit) return
            busy = true
            remoteBtn.classList.add('is-saving')
            // Free HTTP/1.1 sockets held by incomplete preview thumbnails so saveRemote returns immediately.
            panel.querySelectorAll('img').forEach(im => { if (!im.complete) im.removeAttribute('src') })
            try {
                const r = await stickersApi.saveRemote(hit)
                if (!r?.ok || !r.data?.sticker?.id) {
                    toast(r?.error || tt('表情保存失败', 'Failed to save sticker'), { error: true })
                    remoteBtn.classList.remove('is-saving')
                    busy = false
                    return
                }
                const savedId = r.data.sticker.id
                closePanel?.()
                onSticker(savedId)
            } catch (err) {
                toast(String(err?.message || tt('表情保存失败', 'Failed to save sticker')), { error: true })
                remoteBtn.classList.remove('is-saving')
                busy = false
            }
        }
    }
}

// The words of several messages as one: who said each, in order.
export const mergedText = (messages, nameOf) => messages.map(m =>
    `${nameOf(m)}: ${m.text || (m.files || []).map(f => `[${f.name}]`).join(' ')}`.trim()).join('\n')

// Where to, a note, and one by one or as one message. Resolves to {targets, note, merged} or null.
export function forwardDialog({ threads, count, picture, textOnly = false }) {
    return new Promise(done => {
        let answer = null, merged = false
        const chosen = new Set()
        const d = dialog(`<header class="dlg-head"><h5>${tt('转发', 'Forward')}${count > 1 ? ` · ${count}` : ''}</h5>
            <button type="button" class="pg-ic" data-dismiss aria-label="${tt('关闭', 'Close')}">${icon('close')}</button></header>
            <div class="tk-forward">
              <input type="search" class="field" data-find placeholder="${tt('搜索会话', 'Search chats')}" aria-label="${tt('搜索会话', 'Search chats')}">
              <div class="tk-targets" role="listbox" aria-multiselectable="true"></div>
              ${count > 1 ? `<div class="seg" role="radiogroup" aria-label="${tt('转发方式', 'Forward as')}">${[[0, tt('逐条', 'One by one')], [1, tt('合并', 'Merged')]].map(([v, name]) =>
                `<button type="button" role="radio" aria-checked="${!v}" data-merge="${v}">${name}</button>`).join('')}</div>` : ''}
              <input class="field" data-note placeholder="${tt('附言', 'Add a note')}" aria-label="${tt('附言', 'Add a note')}">
            </div>
            <div class="row"><span class="res"></span><button type="button" class="btn quiet" data-no>${tt('取消', 'Cancel')}</button><button type="button" class="btn" data-yes disabled>${tt('发送', 'Send')}</button></div>`,
        { onClose:() => done(answer) })
        d.classList.add('has-head')
        const box = d.querySelector('.tk-targets'), find = d.querySelector('[data-find]'), yes = d.querySelector('[data-yes]')
        const draw = () => {
            const q = find.value.trim().toLowerCase()
            const shown = threads.filter(t => t.name.toLowerCase().includes(q))
            box.innerHTML = shown.map(t => {
                const off = t.group && textOnly
                return `<button type="button" role="option" aria-selected="${chosen.has(t.key)}" data-key="${esc(t.key)}"${off ? ' disabled' : ''}>${picture(t)}<span>${esc(t.name)}</span>${chosen.has(t.key) ? icon('check', 14) : ''}</button>`
            }).join('') || `<div class="tk-none">${tt('空', 'Empty')}</div>`
            yes.disabled = !chosen.size
        }
        find.oninput = draw
        box.onclick = e => {
            const key = e.target.closest('[data-key]')?.dataset.key
            if (!key) return
            if (!chosen.delete(key)) chosen.add(key)
            draw()
        }
        for (const b of d.querySelectorAll('[data-merge]')) b.onclick = () => {
            merged = b.dataset.merge === '1'
            d.querySelectorAll('[data-merge]').forEach(x => x.setAttribute('aria-checked', x === b))
        }
        d.querySelector('[data-no]').onclick = d.querySelector('[data-dismiss]').onclick = closeDialog
        yes.onclick = () => {
            answer = { targets:threads.filter(t => chosen.has(t.key)), note:d.querySelector('[data-note]').value.trim(), merged }
            closeDialog()
        }
        draw()
        find.focus()
    })
}
