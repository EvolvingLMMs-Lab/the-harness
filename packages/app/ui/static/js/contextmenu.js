// Unified desktop context-menu layer, aligned with T3 Code (DesktopWindow.ts,
// externalLinkContextMenu.ts, ThreadTerminalDrawer.tsx), OpenCode (environment.ts),
// and VS Code (workbench/chat selection hygiene).
//
// Design:
//   - buildContextMenuSpec(ctx) is a pure function mapping a DOM snapshot to declarative menu
//     descriptors so every branch and disabled state is directly unit-testable in Node.
//   - mount(app) attaches one document-level contextmenu handler that suppresses the raw
//     WebView2/browser menu everywhere (preserving Shift+Right-Click in dev/browser mode for
//     DevTools inspection) and dispatches only existing app actions.
import { tt } from './i18n.js'
import { post } from './api.js'
import { menu, copy, copyImage, toast, said } from './ui.js'
import * as keys from './keys.js'
import * as composer from './composer.js'
import * as commons from './commons.js'
import { previewQuery } from './shared_preview_logic.js'
import * as panel from './panel.js'
import { openAttachmentPreview, openUrlPreview } from './attachments.js'
import { localFileContext, revealInFileManager, revealLabel } from './file-reveal.js'

const k = (combo) => keys.label(combo)

export function parseSafeExternalUrl(raw) {
    if (!raw || typeof raw !== 'string') return null
    try {
        const u = new URL(raw, typeof location !== 'undefined' ? location.href : 'http://localhost/')
        if (u.protocol === 'http:' || u.protocol === 'https:') return u.href
    } catch {}
    return null
}

// Resolve whether a plain left-click on an <a href> should open in the integrated browser tab.
// Right-click -> "Open in system browser", modifier clicks, downloads, modal dialogs, and non-chat
// views fall through to the browser/system default.
export function resolveInAppLinkUrl(anchor, event = null, { inChat = true } = {}) {
    if (!inChat || !anchor) return null
    if (event) {
        if (event.defaultPrevented) return null
        if (event.button != null && event.button !== 0) return null
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return null
    }
    if (typeof anchor.hasAttribute === 'function' && anchor.hasAttribute('download')) return null
    if (anchor.dataset && (anchor.dataset.act || anchor.dataset.external === '1')) return null
    if (typeof anchor.closest === 'function' && anchor.closest('dialog')) return null
    const rawHref = typeof anchor.getAttribute === 'function' ? anchor.getAttribute('href') : (anchor.href || '')
    const trimmed = String(rawHref || '').trim()
    if (!/^https?:\/\//i.test(trimmed)) return null
    return parseSafeExternalUrl(trimmed)
}

export function parseMailtoAddress(raw) {
    if (!raw || typeof raw !== 'string') return null
    try {
        const u = new URL(raw)
        if (u.protocol !== 'mailto:' || !u.pathname) return null
        try { return decodeURIComponent(u.pathname) } catch { return u.pathname }
    } catch { return null }
}

export function formatQuoteText(text, { code = false } = {}) {
    const clean = String(text || '').replace(/\r\n/g, '\n').trim()
    if (!clean) return ''
    if (code) {
        if (!clean.includes('\n') && !clean.includes('`')) return '`' + clean + '`'
        return '```\n' + clean + '\n```\n'
    }
    return clean.split('\n').map((l) => `> ${l}`).join('\n') + '\n\n'
}

function joinPath(root, rel) {
    if (!root || !rel) return ''
    const sep = root.includes('\\') ? '\\' : '/'
    const cleanRoot = root.replace(/[\\/]+$/, '')
    const cleanRel = rel.replace(/^[\\/]+/, '').replace(/[\\/]/g, sep)
    return `${cleanRoot}${sep}${cleanRel}`
}

function fileRevealPath(fileRef) {
    return fileRef && !fileRef.ssh ? (fileRef.revealPath || fileRef.fullPath || '') : ''
}

const revealItem = () => ({ id: 'open-folder', label: revealLabel(), icon: 'folder' })

function trimSeparators(items) {
    const out = []
    for (const it of items) {
        if (!it) continue
        if (it === '-') {
            if (!out.length || out[out.length - 1] === '-') continue
            out.push('-')
        } else {
            out.push(it)
        }
    }
    while (out.length && out[out.length - 1] === '-') out.pop()
    return out
}

// Pure context-menu resolver: snapshot -> declarative item specs.
export function buildContextMenuSpec(ctx = {}) {
    const items = []

    // 1. Integrated Terminal (aligned with T3 Code ThreadTerminalDrawer.tsx:420-455)
    if (ctx.terminal) {
        const { alive, hasSelection } = ctx.terminal
        return [
            { id: 'term-add-to-chat', label: tt('添加到对话', 'Add to chat'), icon: 'chat', disabled: !hasSelection },
            { id: 'term-copy', label: tt('复制', 'Copy'), icon: 'copy', keys: k(keys.mac ? 'mod+c' : 'mod+shift+c'), disabled: !hasSelection },
            { id: 'term-paste', label: tt('粘贴', 'Paste'), icon: 'paste', keys: k(keys.mac ? 'mod+v' : 'mod+shift+v'), disabled: !alive },
            '-',
            { id: 'term-select-all', label: tt('全选', 'Select all'), icon: 'selectAll' },
            { id: 'term-clear', label: tt('清屏', 'Clear'), icon: 'clear', disabled: !alive },
            { id: 'term-scroll-bottom', label: tt('回到最新', 'Jump to latest'), icon: 'latest' },
        ]
    }

    // 1b. Workbench panel tab
    if (ctx.workbenchTab) {
        const { hasOthers } = ctx.workbenchTab
        return [
            { id: 'tab-close', label: tt('关闭', 'Close'), icon: 'close' },
            { id: 'tab-close-others', label: tt('关闭其他标签页', 'Close other tabs'), icon: 'close', disabled: !hasOthers },
            { id: 'tab-close-all', label: tt('关闭全部标签页', 'Close all tabs'), icon: 'close' },
        ]
    }

    // 1c. Commons room row (left rail or room bar menu)
    if (ctx.commonsRoom) {
        const { canDelete } = ctx.commonsRoom
        const roomItems = [
            { id: 'cm-room-rename', label: tt('重命名…', 'Rename…'), icon: 'edit', keys: 'F2' },
            { id: 'cm-room-copy', label: tt('复制房间名', 'Copy room name'), icon: 'copy' },
        ]
        if (canDelete) {
            roomItems.push('-', { id: 'cm-room-delete', label: tt('删除房间…', 'Delete room…'), icon: 'trash', keys: k('delete'), danger: true })
        }
        return roomItems
    }

    // 1d. Commons shared file row
    if (ctx.commonsFile) {
        return [
            { id: 'cm-file-open', label: tt('打开文件', 'Open file'), icon: 'file' },
            ...(ctx.commonsFile.editable !== false ? [{ id: 'cm-file-edit', label: tt('编辑文件', 'Edit file'), icon: 'edit' }] : []),
            { id: 'cm-file-copy-path', label: tt('复制路径', 'Copy path'), icon: 'copy' },
            '-',
            { id: 'cm-file-delete', label: tt('删除…', 'Delete…'), icon: 'trash', danger: true },
        ]
    }

    // 2. Editable controls: input / textarea / contenteditable (aligned with T3 Code DesktopWindow.ts:752-773 & OpenCode environment.ts:17-37)
    if (ctx.editable) {
        const { readOnly, disabled, hasSelection, valueLength } = ctx.editable
        const canModify = !readOnly && !disabled
        return [
            { id: 'edit-cut', label: tt('剪切', 'Cut'), icon: 'cut', keys: k('mod+x'), disabled: !hasSelection || !canModify },
            { id: 'edit-copy', label: tt('复制', 'Copy'), icon: 'copy', keys: k('mod+c'), disabled: !hasSelection },
            { id: 'edit-paste', label: tt('粘贴', 'Paste'), icon: 'paste', keys: k('mod+v'), disabled: !canModify },
            { id: 'edit-paste-plain', label: tt('粘贴为纯文本', 'Paste as plain text'), icon: 'paste', keys: k('mod+shift+v'), disabled: !canModify },
            '-',
            { id: 'edit-select-all', label: tt('全选', 'Select All'), icon: 'selectAll', keys: k('mod+a'), disabled: valueLength === 0 },
        ]
    }

    // 3. Links (aligned with T3 Code externalLinkContextMenu.ts:28-32 & DesktopWindow.ts:712-735)
    if (ctx.link) {
        if (ctx.link.external) {
            if (ctx.link.canPreview !== false) {
                items.push({ id: 'open-link-preview', label: tt('在内置浏览器打开', 'Open in integrated browser'), icon: 'browser' })
            }
            items.push(
                { id: 'open-link-external', label: tt('在外部浏览器打开', 'Open in system browser'), icon: 'external' },
                { id: 'copy-link', label: tt('复制链接', 'Copy Link'), icon: 'copy' },
            )
        } else if (ctx.link.mailto) {
            items.push({ id: 'copy-email', label: tt('复制邮箱地址', 'Copy Email Address'), icon: 'copy' })
        } else if (ctx.link.href) {
            items.push({ id: 'copy-link', label: tt('复制链接', 'Copy Link'), icon: 'copy' })
        }
        items.push('-')
    }

    // 4. Images (aligned with T3 Code DesktopWindow.ts:737-750 & Discord lightbox menu)
    if (ctx.image) {
        if (ctx.image.hasLightbox) items.push({ id: 'view-image', label: tt('查看大图', 'View image'), icon: 'image' })
        if (ctx.image.src) items.push({ id: 'copy-image', label: tt('复制图片', 'Copy Image'), icon: 'copy' })
        if (ctx.image.src && (ctx.image.inLightbox || ctx.image.downloadName)) {
            items.push({ id: 'download-image', label: tt('另存为', 'Save as'), icon: 'download' })
        }
        items.push('-')
    }

    // 4b. Attachment file cards (e.g., .msg-att-card in Talk/Chat)
    if (ctx.attFile) {
        if (ctx.attFile.canPreview !== false) {
            items.push({ id: 'att-file-preview', label: tt('轻量预览', 'Quick preview'), icon: 'file' })
        }
        if (ctx.attFile.url) {
            items.push({ id: 'att-file-save', label: tt('另存为', 'Save as'), icon: 'download' })
        }
        if (ctx.attFile.localPath) {
            items.push({ id: 'att-file-reveal', label: revealLabel(), icon: 'folder' })
        }
        items.push('-')
    }

    // 5. Text selection actions
    if (ctx.selectionText) {
        items.push(
            { id: 'copy-selection', label: tt('复制', 'Copy'), icon: 'copy', keys: k('mod+c') },
            { id: 'quote-selection', label: tt('引用到输入框', 'Add to chat'), icon: 'chat' },
            '-',
        )
    }

    // 6. File references (inline .md-file / .ts-file, file tree row, file viewer, diff card)
    if (ctx.fileRef) {
        const f = ctx.fileRef
        if (f.source !== 'viewer' && !f.isDir) {
            items.push({ id: 'open-file', label: tt('打开文件', 'Open file'), icon: 'file' })
        }
        items.push(
            { id: 'mention-file', label: tt('@ 引用到对话', 'Mention in chat'), icon: 'plus' },
            { id: 'copy-path', label: tt('复制路径', 'Copy path'), icon: 'copy' },
        )
        if (f.fullPath && !f.ssh) {
            items.push({ id: 'open-vscode', label: tt('在 VS Code 打开', 'Open in VS Code'), icon: 'external' })
        }
        if (fileRevealPath(f)) items.push(revealItem())
        if (ctx.diffPath) {
            items.push('-', { id: 'revert-diff', label: tt('撤销改动…', 'Revert changes…'), icon: 'rewind', danger: true })
        }
        items.push('-')
    }

    // 7. Code block
    if (ctx.codeBlock) {
        items.push({ id: 'copy-code', label: tt('复制代码', 'Copy code'), icon: 'copy' }, '-')
    }

    // 8. Artifact viewer or inline card
    if (ctx.artifact) {
        const { kind, path, viewing } = ctx.artifact
        const copyLabel = viewing && panel.artifactCopyLabel(kind)
        if (copyLabel) items.push({ id: 'artifact-copy', label: copyLabel, icon: 'copy' })
        if (path) {
            if (viewing) items.push({ id: 'artifact-open-external', label: tt('在外部打开', 'Open externally'), icon: 'external' })
            if (!fileRevealPath(ctx.fileRef)) items.push(revealItem())
        }
        items.push('-')
    }

    // 9. Message bubble actions (reuse existing message actions)
    if (ctx.message) {
        if (ctx.message.hasText) {
            items.push({
                id: 'msg-copy',
                label: ctx.message.role === 'assistant' ? tt('复制 Markdown', 'Copy Markdown') : tt('复制消息', 'Copy message'),
                icon: 'copy',
            })
        }
        if (ctx.message.role === 'assistant') {
            items.push({ id: 'msg-regen', label: tt('重新生成', 'Regenerate'), icon: 'retry' })
        } else if (ctx.message.role === 'user') {
            items.push({ id: 'msg-rewind', label: tt('回退到此处', 'Undo to this point'), icon: 'rewind' })
        }
        items.push('-')
    }

    // 9b. Commons room message actions
    if (ctx.commonsMessage) {
        const cm = ctx.commonsMessage
        items.push({ id: 'cm-msg-reply', label: tt('回复', 'Reply'), icon: 'chat' })
        if (cm.hasText) {
            items.push({ id: 'cm-msg-copy', label: tt('复制消息', 'Copy message'), icon: 'copy' })
        }
        if (previewQuery('message', cm)) {
            items.push({ id: 'cm-msg-preview', label: tt('预览共享文件', 'Preview shared file'), icon: 'file' })
        }
        if (!cm.fromOwner && (cm.name || cm.sender)) {
            items.push({ id: 'cm-msg-mention', label: tt(`@ 提及 ${cm.name || cm.sender}`, `Mention @${cm.name || cm.sender}`), icon: 'plus' })
        }
        items.push('-', { id: 'cm-msg-delete', label: tt('删除消息…', 'Delete message…'), icon: 'trash', danger: true }, '-')
    }

    // 10. Scoped Select All inside readable content areas
    if (ctx.inSelectableArea && (!ctx.fileRef || ctx.fileRef.source === 'viewer' || ctx.fileRef.source === 'diff')) {
        items.push({ id: 'select-all-scope', label: tt('全选', 'Select All'), icon: 'selectAll', keys: k('mod+a') })
    }

    return trimSeparators(items)
}

function getSelectedText() {
    if (typeof window === 'undefined' || typeof window.getSelection !== 'function') return ''
    const sel = window.getSelection()
    return sel && !sel.isCollapsed ? String(sel.toString() || '') : ''
}

function editableElementOf(target) {
    if (!target || typeof target.closest !== 'function') return null
    const el = target.closest('input, textarea, [contenteditable="true"], [contenteditable=""]')
    if (!el) return null
    if (el.tagName === 'INPUT') {
        const type = (el.type || 'text').toLowerCase()
        if (['button', 'submit', 'reset', 'checkbox', 'radio', 'file', 'range', 'color', 'hidden'].includes(type)) return null
    }
    return el
}

function downloadImageSrc(src, filename = 'image.png') {
    if (!src || typeof document === 'undefined') return
    const a = document.createElement('a')
    a.href = src
    a.download = filename || 'image.png'
    a.rel = 'noopener noreferrer'
    a.style.display = 'none'
    document.body.appendChild(a)
    a.click()
    a.remove()
}

function replaceEditableRange(el, start, end, text) {
    el.focus()
    if (typeof el.setRangeText === 'function') {
        el.setRangeText(text, start, end, 'end')
    } else if ('value' in el) {
        el.value = el.value.slice(0, start) + text + el.value.slice(end)
        if (typeof el.setSelectionRange === 'function') {
            const pos = start + text.length
            el.setSelectionRange(pos, pos)
        }
    }
    el.dispatchEvent(new Event('input', { bubbles: true }))
}

function isDevEscapeAllowed(e) {
    if (!e.shiftKey) return false
    if (typeof window === 'undefined') return false
    // Allow Shift+Right-Click to reach native DevTools in plain browser or Dev builds
    if (!window.__TAURI_INTERNALS__) return true
    return /dev/i.test(document.title || '')
}

export function openCommonsRoomMenu(app, roomId, anchor = null, point = null) {
    if (!roomId) return
    const r = commons.getRoomById(roomId) || { id: roomId, title: roomId }
    const spec = buildContextMenuSpec({
        commonsRoom: { id: r.id, title: r.title || r.id, canDelete: r.id !== 'lounge' },
    })
    const handlers = {
        'cm-room-rename': () => commons.renameRoom(app, r.id),
        'cm-room-copy': () => commons.copyRoomName(r.id),
        'cm-room-delete': () => commons.deleteRoom(app, r.id),
    }
    menu(anchor, spec.map((it) => (it === '-' ? '-' : { ...it, run: handlers[it.id] })), {
        point,
        label: `#${r.title || r.id}`,
    })
}

export function mount(app) {
    if (app) {
        app.openCommonsRoomMenu = (roomId, anchor = null, point = null) => openCommonsRoomMenu(app, roomId, anchor, point)
    }
    document.addEventListener('contextmenu', (e) => {
        if (e.defaultPrevented) return
        if (isDevEscapeAllowed(e)) return

        const target = e.target && e.target.nodeType === 3 ? e.target.parentElement : e.target
        if (!target || typeof target.closest !== 'function') { e.preventDefault(); return }

        // Suppress raw WebView2/browser context menu everywhere in the app shell
        e.preventDefault()

        const point = { x: e.clientX, y: e.clientY }

        // 1. Terminal drawer
        if (target.closest('.term-host')) {
            const term = panel.getTerminalContext(app)
            if (!term) return
            const selText = term.hasSelection ? term.getSelection() : ''
            const spec = buildContextMenuSpec({ terminal: { alive: term.alive, hasSelection: !!selText } })
            const handlers = {
                'term-add-to-chat': () => { if (selText) { composer.insertText(formatQuoteText(selText, { code: true })); term.clearSelection() } },
                'term-copy': () => { if (selText) { copy(selText, tt('已复制', 'Copied')); term.clearSelection() } },
                'term-paste': () => term.paste(),
                'term-select-all': () => term.selectAll(),
                'term-clear': () => term.clear(),
                'term-scroll-bottom': () => term.scrollToBottom(),
            }
            menu(null, spec.map((it) => (it === '-' ? '-' : { ...it, run: handlers[it.id] })), { point, label: tt('终端', 'Terminal') })
            return
        }

        // 2. Editable input / textarea
        const ed = editableElementOf(target)
        if (ed) {
            const isInput = ed.tagName === 'INPUT' || ed.tagName === 'TEXTAREA'
            const start = isInput ? (ed.selectionStart ?? 0) : 0
            const end = isInput ? (ed.selectionEnd ?? 0) : 0
            const selected = isInput ? ed.value.slice(start, end) : getSelectedText()
            const spec = buildContextMenuSpec({
                editable: {
                    readOnly: !!ed.readOnly,
                    disabled: !!ed.disabled,
                    hasSelection: selected.length > 0,
                    valueLength: isInput ? ed.value.length : (ed.textContent || '').length,
                },
            })
            const pasteText = async ({ plain = false } = {}) => {
                if (!navigator.clipboard || !navigator.clipboard.readText) {
                    toast(tt('无法读取剪贴板，请使用快捷键粘贴', 'Clipboard read unavailable; use keyboard paste'), { error: true })
                    return
                }
                try {
                    const raw = await navigator.clipboard.readText()
                    const text = plain ? String(raw || '').replace(/\r\n?/g, '\n') : raw
                    if (!text) return
                    if (isInput) replaceEditableRange(ed, start, end, text)
                    else try { document.execCommand('insertText', false, text) } catch {}
                } catch {
                    toast(tt('剪贴板权限被拒绝', 'Clipboard permission denied'), { error: true })
                }
            }
            const handlers = {
                'edit-cut': async () => {
                    if (!selected) return
                    await copy(selected, tt('已剪切', 'Cut'))
                    if (isInput) replaceEditableRange(ed, start, end, '')
                    else try { document.execCommand('delete') } catch {}
                },
                'edit-copy': () => { if (selected) copy(selected, tt('已复制', 'Copied')) },
                'edit-paste': () => pasteText({ plain: false }),
                'edit-paste-plain': () => pasteText({ plain: true }),
                'edit-select-all': () => {
                    ed.focus()
                    if (typeof ed.select === 'function') ed.select()
                    else keys.selectContents(ed)
                },
            }
            menu(null, spec.map((it) => (it === '-' ? '-' : { ...it, run: handlers[it.id] })), { point, label: tt('编辑', 'Edit') })
            return
        }

        // 2b. Workbench panel tab
        const tabEl = target.closest('.pg-tab[data-tab-id]')
        if (tabEl) {
            const tabId = tabEl.dataset.tabId
            const info = panel.getContextInfo(app)
            const spec = buildContextMenuSpec({ workbenchTab: { hasOthers: (info.tabCount || 0) > 1 } })
            const handlers = {
                'tab-close': () => panel.closeTab(app, tabId),
                'tab-close-others': () => panel.closeOtherTabs(app, tabId),
                'tab-close-all': () => panel.closeAllTabs(app),
            }
            menu(null, spec.map((it) => (it === '-' ? '-' : { ...it, run: handlers[it.id] })), { point, label: tt('标签页', 'Tab') })
            return
        }

        // 2c. Commons room row
        const cmRoomEl = target.closest('.cm-room-row[data-room], .cm-room-btn[data-room]')
        if (cmRoomEl && cmRoomEl.dataset.room) {
            openCommonsRoomMenu(app, cmRoomEl.dataset.room, null, point)
            return
        }

        // 2d. Commons shared file row
        const cmFileEl = target.closest('.cm-file-btn[data-arg]')
        if (cmFileEl && cmFileEl.dataset.arg) {
            const fpath = cmFileEl.dataset.arg
            const meta = commons.getFileByPath(fpath)
            const isBinaryImg = meta && meta.kind === 'image' && !/\.svg$/i.test(fpath)
            const spec = buildContextMenuSpec({ commonsFile: { path: fpath, editable: !isBinaryImg } })
            const handlers = {
                'cm-file-open': () => commons.openSharedFile(app, fpath, { edit: false }),
                'cm-file-edit': () => commons.openSharedFile(app, fpath, { edit: true }),
                'cm-file-copy-path': () => copy(fpath, tt('路径已复制', 'Path copied')),
                'cm-file-delete': () => commons.deleteSharedFile(app, fpath),
            }
            menu(null, spec.map((it) => (it === '-' ? '-' : { ...it, run: handlers[it.id] })), { point, label: fpath })
            return
        }

        // 3. Snapshot non-editable context
        const inCommons = !!target.closest('.pg-commons')
        const inTalkStage = !!target.closest('.msg-main-wrap')
        const selectionText = getSelectedText()
        const panelInfo = panel.getContextInfo(app)

        const anchorEl = target.closest('a[href]')
        const rawHref = anchorEl ? anchorEl.getAttribute('href') : ''
        const extUrl = parseSafeExternalUrl(rawHref)
        const mailto = parseMailtoAddress(rawHref)
        const link = anchorEl && rawHref ? { href: extUrl || rawHref, external: !!extUrl, mailto, canPreview: !inCommons } : null

        const imgBtn = target.closest('[data-act="att-lightbox"]')
        const inLightbox = !!target.closest('dialog.att-lightbox')
        const imgEl = target.closest('img') || (imgBtn ? imgBtn.querySelector('img') : null)
        const image = imgEl && imgEl.getAttribute('src') ? {
            src: imgEl.currentSrc || imgEl.getAttribute('src'),
            hasLightbox: !!imgBtn && !inLightbox,
            inLightbox,
            downloadName: imgEl.getAttribute('alt') || (imgBtn && imgBtn.getAttribute('title')) || '',
        } : null

        const attCard = target.closest('.msg-att-card[data-act="att-preview"]')
        let attFile = null
        let attGroupItems = []
        let attIdx = 0
        if (attCard) {
            const grp = attCard.closest('[data-lightbox-group]')
            if (grp) {
                try { attGroupItems = JSON.parse(grp.dataset.lightboxGroup || '[]') } catch { attGroupItems = [] }
            }
            attIdx = Math.max(0, Number(attCard.dataset.idx || 0))
            const item = attGroupItems[attIdx] || {}
            attFile = {
                name: item.name || attCard.getAttribute('title') || 'file',
                url: item.url || '',
                localPath: item.local_path || attCard.dataset.localPath || '',
                canPreview: Boolean(item.url),
            }
        }

        // File context: inline chip, file tree row, file viewer, or diff card
        let fileRef = null
        let diffPath = null
        const inlineFile = target.closest('[data-act="open-file"], .md-file, .ts-file')
        const treeRow = target.closest('[data-ft-path]')
        const diffCard = target.closest('.df-card')
        const inFileViewer = panelInfo.fileViewing && target.closest('.pg-pane, .pg-panel-acts')

        if (inlineFile) {
            const p = inlineFile.dataset.path || inlineFile.dataset.arg || ''
            if (p) {
                const basePath = inlineFile.closest('[data-base-path]')?.dataset.basePath || ''
                const absolute = panel.isAbsoluteLocalPath(p)
                const local = !panelInfo.fileSsh && (absolute || !/^(?:[\\/]{2}|[a-z][a-z0-9+.-]*:\/\/)/i.test(p))
                let fullPath = ''
                if (local && absolute) fullPath = p
                else if (local && !basePath) fullPath = joinPath(panelInfo.fileRoot, p)
                fileRef = {
                    path: p,
                    basePath,
                    line: inlineFile.dataset.line ? Number(inlineFile.dataset.line) : null,
                    fullPath,
                    revealPath: local && !absolute && app.identity?.id ? p : '',
                    isDir: false,
                    ssh: panelInfo.fileSsh,
                    source: 'inline',
                }
            }
        } else if (treeRow) {
            const p = treeRow.dataset.ftPath || ''
            if (p) {
                fileRef = {
                    path: p,
                    line: null,
                    fullPath: panelInfo.fileRoot && !panelInfo.fileSsh ? joinPath(panelInfo.fileRoot, p) : '',
                    isDir: treeRow.dataset.ftDir === '1',
                    ssh: panelInfo.fileSsh,
                    source: 'tree',
                }
            }
        } else if (diffCard) {
            const openBtn = diffCard.querySelector('[data-ch-open]')
            const revBtn = diffCard.querySelector('[data-ch-revert]')
            const p = (openBtn && openBtn.dataset.chOpen) || (revBtn && revBtn.dataset.chRevert) || ''
            if (p) {
                diffPath = revBtn ? revBtn.dataset.chRevert : null
                fileRef = {
                    path: p,
                    line: null,
                    fullPath: panelInfo.diffSsh ? '' : joinPath(panelInfo.diffRoot, p),
                    isDir: false,
                    ssh: panelInfo.diffSsh,
                    source: 'diff',
                }
            }
        } else if (inFileViewer) {
            const fv = panelInfo.fileViewing
            fileRef = {
                path: fv.path || '',
                line: null,
                fullPath: fv.full_path || '',
                isDir: false,
                ssh: !!fv.ssh,
                source: 'viewer',
            }
        }

        const cbEl = target.closest('.md .cb, .cb') || target.closest('pre code')?.closest('pre')
        const inlineArtifactPath = target.closest('[data-artifact-path]')?.dataset.artifactPath
        const viewing = panelInfo.artifactViewing
        let artifact = null
        if (inlineArtifactPath) {
            artifact = { path: inlineArtifactPath }
        } else if (viewing && target.closest('[data-artifact-view], .pg-panel-acts')) {
            artifact = { viewing: true, path: viewing.path || '', kind: panel.artifactKind(viewing) }
        }

        const msgWrap = target.closest('.pe-user-wrap[data-seq], .pe.say[data-seq]')
        let message = null
        let msgRec = null
        if (msgWrap && msgWrap.dataset.seq != null) {
            const seq = msgWrap.dataset.seq
            msgRec = app.record ? app.record(seq) : null
            const isUser = msgWrap.classList.contains('pe-user-wrap') || msgWrap.classList.contains('me')
            message = {
                seq,
                role: isUser ? 'user' : 'assistant',
                hasText: !!(msgRec && msgRec.text),
            }
        }

        const cmMsgEl = target.closest('.cm-msg[data-mid]')
        let commonsMessage = null
        let cmMsgRec = null
        if (cmMsgEl && cmMsgEl.dataset.mid) {
            const mid = cmMsgEl.dataset.mid
            const cmFeed = cmMsgEl.closest('.cm-feed')
            const roomId = (cmFeed && cmFeed.dataset && cmFeed.dataset.room) || 'lounge'
            cmMsgRec = commons.getMessageById(mid, roomId)
            const fallbackText = (cmMsgEl.querySelector('.cm-msg-text') && cmMsgEl.querySelector('.cm-msg-text').textContent) || ''
            commonsMessage = {
                room: roomId,
                id: mid,
                message_id: cmMsgRec?.message_id ?? cmMsgRec?.id,
                has_shared_artifact: cmMsgRec?.has_shared_artifact,
                sender: (cmMsgRec && cmMsgRec.sender) || '',
                name: (cmMsgRec && cmMsgRec.name) || (cmMsgEl.querySelector('.cm-msg-meta b') && cmMsgEl.querySelector('.cm-msg-meta b').textContent) || '',
                fromOwner: cmMsgRec ? !!cmMsgRec.from_owner : cmMsgEl.classList.contains('from-owner'),
                hasText: Boolean((cmMsgRec && cmMsgRec.text) || fallbackText.trim()),
            }
        }

        const scopeEl = keys.findSelectableScope(target)
        const inSelectableArea = !!(target.closest('.pg-feed, .cm-feed, .cm-file-view, .cm-sc-detail-body, .fv-body, .art-view, .pg-diff, .dlg .logs, .dlg .logtail'))

        const spec = buildContextMenuSpec({
            selectionText,
            link,
            image,
            attFile,
            fileRef,
            diffPath,
            codeBlock: !!cbEl,
            artifact,
            message,
            commonsMessage,
            inSelectableArea,
        })
        if (!spec.length) return

        const handlers = {
            'open-link-preview': () => link && (inTalkStage ? openUrlPreview(link.href) : panel.openUrl(app, link.href)),
            'open-link-external': () => link && window.open(link.href, '_blank', 'noopener'),
            'copy-link': () => link && copy(link.href, tt('链接已复制', 'Link copied')),
            'copy-email': () => link && link.mailto && copy(link.mailto, tt('邮箱已复制', 'Email copied')),
            'view-image': () => imgBtn && app.openLightbox && app.openLightbox(imgBtn),
            'copy-image': () => image && copyImage(image.src),
            'download-image': () => image && downloadImageSrc(image.src, image.downloadName || 'image.png'),
            'att-file-preview': () => {
                if (attGroupItems.length) openAttachmentPreview(attGroupItems, attIdx)
                else if (attCard && app.openLightbox) app.openLightbox(attCard)
            },
            'att-file-save': () => attFile && attFile.url && downloadImageSrc(attFile.url, attFile.name || 'file'),
            'att-file-reveal': () => attFile && attFile.localPath && revealInFileManager(attFile.localPath),
            'copy-selection': () => copy(selectionText, tt('已复制', 'Copied')),
            'quote-selection': () => {
                const isCode = !!(cbEl || inFileViewer || diffCard)
                const quoted = formatQuoteText(selectionText, { code: isCode })
                if (inCommons) commons.insertComposerText(quoted, app)
                else composer.insertText(quoted)
            },
            'open-file': () => fileRef && panel.openFile(app, fileRef.path, fileRef.line, { basePath: fileRef.basePath }),
            'mention-file': () => fileRef && composer.insertText(`@file:${fileRef.path} `),
            'copy-path': () => fileRef && copy(fileRef.path, tt('路径已复制', 'Path copied')),
            'open-vscode': async () => {
                if (!fileRef || !fileRef.fullPath) return
                const r = await post('/api/app/open_path', { path: fileRef.fullPath, editor: 'code' })
                if (!r.ok) said(r)
            },
            'open-folder': () => {
                const filePath = fileRevealPath(fileRef)
                const path = filePath || artifact?.path
                if (!path) return
                const context = panel.isAbsoluteLocalPath(path) ? undefined : localFileContext(app, filePath ? fileRef.basePath : '')
                return revealInFileManager(path, context)
            },
            'revert-diff': () => diffPath && panel.revertFile(app, diffPath),
            'copy-code': () => {
                const pre = cbEl && (cbEl.tagName === 'PRE' ? cbEl : cbEl.querySelector('pre'))
                if (pre) copy(pre.textContent || '', tt('代码已复制', 'Code copied'))
            },
            'artifact-copy': () => panel.copyViewingArtifact(app),
            'artifact-open-external': () => artifact && artifact.path && panel.openViewingArtifactExternal(artifact.path),
            'msg-copy': () => msgRec && msgRec.text && copy(msgRec.text, tt('已复制', 'Copied')),
            'msg-regen': () => message && app.regenerate && app.regenerate(message.seq),
            'msg-rewind': () => message && app.rewindTo && app.rewindTo(message.seq),
            'cm-msg-reply': () => commonsMessage && commons.replyToMessage(commonsMessage.room, commonsMessage.id),
            'cm-msg-preview': () => commons.previewMessage(commonsMessage.room, commonsMessage.id),
            'cm-msg-copy': () => {
                const raw = (cmMsgRec && cmMsgRec.text) || (cmMsgEl && cmMsgEl.querySelector('.cm-msg-text') && cmMsgEl.querySelector('.cm-msg-text').textContent) || ''
                if (raw) copy(raw, tt('已复制', 'Copied'))
            },
            'cm-msg-mention': () => commonsMessage && commons.mentionMember(app, commonsMessage.name || commonsMessage.sender),
            'cm-msg-delete': () => commonsMessage && commons.deleteMessage(app, commonsMessage.room, commonsMessage.id),
            'select-all-scope': () => scopeEl && keys.selectContents(scopeEl),
        }

        menu(null, spec.map((it) => (it === '-' ? '-' : { ...it, run: handlers[it.id] })), { point, label: tt('右键菜单', 'Context menu') })
    })

    // Default plain left-clicks on http(s) links in chat surfaces (PR rows, markdown links, tool
    // step links, artifact links) to the integrated browser; external opening stays on right-click.
    document.addEventListener('click', (e) => {
        const target = e.target instanceof Element ? e.target : null
        const anchor = target ? target.closest('a[href]') : null
        if (!anchor) return
        const url = resolveInAppLinkUrl(anchor, e, {
            inChat: !!app && app.view === 'chat' && !app.section,
        })
        if (!url) return
        e.preventDefault()
        panel.openUrl(app, url)
    })
}
