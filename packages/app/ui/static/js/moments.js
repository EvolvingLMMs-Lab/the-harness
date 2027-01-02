// Moments is a Level-1 flat canvas backed by `/api/moments/*` and unified participant SSOT.
// Author read watermarks and interaction reminders are persisted on the server; only composer
// drafts and viewport state live here.
import { moments as momentsApi, sessionKey } from './api.js'
import { avatarRevision, renderAvatarHtml } from './avatars.js'
import { sharedCard, showSharedPreview } from './shared_preview.js'
import { previewQuery, sourceLabel } from './shared_preview_logic.js'
import { openAttachmentPreview } from './attachments.js'
import { tt, esc, when } from './i18n.js'
import { icon } from './icons.js'
import { confirm, copy, copyImage, ic, menu, menuOpen, said, isImeComposing } from './ui.js'
import { isStarted as keysStarted } from './keys.js'
import {
    MAX_MOMENT_IMAGE_BYTES, buildMomentContextMenuSpec, computeMomentsBadgeCount,
    filterMomentsByAuthor, formatComposeDraftPreview, getUnreadMomentAuthors, isOwner,
    momentImage, momentRequests, momentSeconds, timeline, validateMomentImageFile,
} from './moments_logic.js'

const PAGE_SIZE = 24
const heart = '<svg viewBox="0 0 24 24" width="17" height="17" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 21 3.7 13a6 6 0 0 1 8.3-8.6A6 6 0 0 1 20.3 13Z"/></svg>'
const list = items => Array.isArray(items) ? items.filter(Boolean) : []
const author = p => p.author_id
const imageOf = p => momentImage(p, location.origin, sessionKey() || '')
const isStickerPost = p => p?.image_kind === 'sticker' || list(p?.media)[0]?.kind === 'sticker'
const photoLabel = () => tt('配图', 'Photo')

function preview(post) {
    const url = imageOf(post)
    if (!url) return
    const mime = list(post.media)[0]?.mime || (isStickerPost(post) ? 'image/webp' : 'image/png')
    openAttachmentPreview([{ name: photoLabel(), mime, url }])
}

function selectedTextWithin(root) {
    if (!root || typeof window === 'undefined' || typeof window.getSelection !== 'function') return ''
    const sel = window.getSelection()
    if (!sel || sel.isCollapsed) return ''
    const text = String(sel.toString() || '')
    if (!text.trim()) return ''
    const anchorIn = sel.anchorNode && root.contains(sel.anchorNode)
    const focusIn = sel.focusNode && root.contains(sel.focusNode)
    return (anchorIn || focusIn) ? text : ''
}

function imageDownloadName(post, url) {
    if (post?.media_id) return post.media_id
    try {
        const seg = new URL(url, location.origin).pathname.split('/').pop()
        if (seg && /\.[a-z0-9]{2,5}$/i.test(seg)) return seg
    } catch { /* ignore */ }
    return 'moment.png'
}

export function mountMoments(app, host, { onUnread, openDirect } = {}) {
    const publishing = tt('发布', 'Publish')
    const prompt = tt('此刻想记点什么…', 'What’s on your mind?')
    host.innerHTML = `<section class="mom-canvas" aria-label="${esc(tt('动态', 'Moments'))}">
        <div class="mom-stream-col">
            <div data-mom-top></div>
            <section class="mom-compose">
                <span class="mom-avatar mom-self"></span>
                <button type="button" class="mom-prompt"></button>
                <div class="mom-editor" hidden>
                    <textarea rows="3" maxlength="4000" placeholder="${esc(prompt)}" aria-label="${esc(prompt)}"></textarea>
                    <div class="mom-preview" hidden><img alt="${esc(photoLabel())}">${ic('close', tt('移除图片', 'Remove image'), { attrs: 'data-remove-photo' })}</div>
                    <div class="mom-controls">
                        <button type="button" class="btn quiet" data-discard>${esc(tt('取消', 'Cancel'))}</button>
                        <button type="button" class="btn" data-publish disabled>${esc(publishing)}</button>
                    </div>
                </div>
                <input type="file" accept="image/png,image/jpeg,image/gif,image/webp" hidden>
                ${ic('image', tt('添加图片', 'Add image'), { attrs: 'data-photo' })}
            </section>
            <div class="mom-notice" role="status"></div>
            <div class="mom-feed"></div>
        </div>
    </section>`
    const find = selector => host.querySelector(selector)
    const canvas = find('.mom-canvas'), top = find('[data-mom-top]'), feed = find('.mom-feed')
    const compose = find('.mom-compose'), notice = find('.mom-notice')
    const editor = find('.mom-editor'), start = find('.mom-prompt'), publish = find('[data-publish]')
    const picker = find('input[type=file]'), input = find('textarea')
    const photo = find('.mom-preview img'), remove = find('[data-remove-photo]')
    const replyDrafts = new Map()
    const pendingWatermarks = new Map()
    let posts = [], active = null, limit = PAGE_SIZE, reply = null
    let watermarks = {}, serverInteractions = [], openedNews = null, pendingReadAuthor = null
    let pendingClearInteractions = false
    let connected = false, pending = false
    let pendingFile = null, pendingFileName = '', previewUrl = '', uploadedMedia = null, dragDepth = 0
    let cursor = null, hasMore = false, pageVersion = 0, fetching = false
    let sseTimer = null, skelTimer = null, disposed = false
    const clearSkeleton = () => {
        if (skelTimer) {
            clearTimeout(skelTimer)
            skelTimer = null
        }
        const sk = feed.querySelector('.mom-skeleton')
        if (sk) sk.remove()
    }
    const scheduleSkeleton = () => {
        if (connected || posts.length || skelTimer) return
        skelTimer = setTimeout(() => {
            skelTimer = null
            if (disposed || connected || posts.length) return
            if (feed.querySelector('.mom-post, .mom-skeleton')) return
            feed.innerHTML = `<div class="mom-skeleton" role="status" aria-label="${esc(tt('正在加载…', 'Loading…'))}">`
                + `<div class="mom-skel-post"><span class="mom-skel-av"></span><div class="mom-skel-body"><span class="mom-skel-line w-sm"></span><span class="mom-skel-line w-lg"></span><span class="mom-skel-line w-md"></span></div></div>`
                + `<div class="mom-skel-post"><span class="mom-skel-av"></span><div class="mom-skel-body"><span class="mom-skel-line w-sm"></span><span class="mom-skel-line w-lg"></span><span class="mom-skel-line w-md"></span></div></div>`
                + `</div>`
        }, 150)
    }

    const myId = () => String(app.me?.participant_id || '').trim()
    const isMine = id => isOwner(id, myId())
    const identity = id => app.identities?.find(i => i.id === id)
    const participantName = (id, fallback = '') => isMine(id)
        ? app.me?.display_name || app.ownerProfile?.owner_name || fallback || tt('我', 'Me')
        : identity(id)?.name || fallback || id
    const name = item => participantName(item?.author_id || item?.actor_id || '', item?.author_name || item?.actor_name || '')
    const selfAvatarUrl = () => {
        const raw = String(app.me?.avatar?.url || '').trim()
        if (!raw) return ''
        if (raw.startsWith('/') || raw.startsWith('http://') || raw.startsWith('https://') || raw.startsWith('data:image/')) return raw
        return ''
    }
    const avatar = (id, size) => {
        if (isMine(id)) {
            const url = selfAvatarUrl()
            if (url) return `<img class="gh-img" src="${esc(url)}" width="${size}" height="${size}" alt="">`
            return `<span class="mom-monogram">${esc(Array.from(participantName(id))[0] || '')}</span>`
        }
        return renderAvatarHtml(identity(id) || { id }, { size })
    }

    function syncUnreadBadge() {
        if (!connected) { onUnread?.(0); return }
        onUnread?.(computeMomentsBadgeCount({
            posts,
            watermarks,
            unreadInteractions: serverInteractions,
            myId: myId(),
        }))
    }

    const hasDraft = () => Boolean(input.value.trim() || pendingFile)
    function revokePreviewUrl() {
        if (!previewUrl) return
        try { URL.revokeObjectURL(previewUrl) } catch { /* ignore */ }
        previewUrl = ''
    }
    function syncComposer() {
        const draft = formatComposeDraftPreview({
            text: input.value,
            hasImage: Boolean(pendingFile),
            prompt,
            tt,
        })
        start.textContent = draft.text
        start.classList.toggle('has-draft', draft.hasDraft)
        publish.disabled = !connected || pending || !(pendingFile || input.value.trim())
        for (const el of [input, find('[data-discard]'), remove, find('[data-photo]')]) {
            el.disabled = pending
        }
    }
    function edit(open) {
        editor.hidden = !open
        start.hidden = open
        syncComposer()
        if (open) input.focus()
        else if (!compose.hidden) start.focus({ preventScroll: true })
    }
    function setPendingFile(file, normalizedName = '') {
        revokePreviewUrl()
        pendingFile = file || null
        pendingFileName = file ? (normalizedName || 'moment.png') : ''
        uploadedMedia = null
        if (pendingFile) {
            previewUrl = URL.createObjectURL(pendingFile)
            photo.src = previewUrl
            photo.parentElement.hidden = false
        } else {
            photo.parentElement.hidden = true
            photo.removeAttribute('src')
        }
        syncComposer()
    }
    function extractClipboardFiles(dt) {
        if (!dt) return []
        if (dt.files && dt.files.length) return Array.from(dt.files)
        const items = dt.items ? Array.from(dt.items) : []
        const files = []
        for (const item of items) {
            if (item && item.kind === 'file') {
                const file = typeof item.getAsFile === 'function' ? item.getAsFile() : null
                if (file) files.push(file)
            }
        }
        return files
    }
    function attach(files) {
        if (pending || !files?.length) return
        const check = validateMomentImageFile(files, MAX_MOMENT_IMAGE_BYTES, { tt })
        if (!check.ok) {
            said(null, check.error)
            return
        }
        edit(true)
        setPendingFile(check.file, check.name)
    }
    const hasFileDrag = e => Array.from(e.dataTransfer?.types || []).includes('Files')
    start.onclick = () => edit(true)
    find('[data-photo]').onclick = () => { edit(true); picker.click() }
    picker.onchange = () => { attach(picker.files); picker.value = '' }
    compose.ondragenter = e => {
        if (pending || !hasFileDrag(e)) return
        e.preventDefault()
        dragDepth++
        compose.classList.add('is-dropping')
    }
    compose.ondragover = e => {
        if (pending || !hasFileDrag(e)) return
        e.preventDefault()
        if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'
        compose.classList.add('is-dropping')
    }
    compose.ondragleave = e => {
        if (!compose.classList.contains('is-dropping')) return
        dragDepth = Math.max(0, dragDepth - 1)
        if (dragDepth === 0 || !compose.contains(e.relatedTarget)) {
            dragDepth = 0
            compose.classList.remove('is-dropping')
        }
    }
    compose.ondrop = e => {
        dragDepth = 0
        compose.classList.remove('is-dropping')
        if (!hasFileDrag(e) && !e.dataTransfer?.files?.length) return
        e.preventDefault()
        attach(e.dataTransfer?.files)
    }
    compose.onpaste = e => {
        const files = extractClipboardFiles(e.clipboardData)
        if (files.length) {
            e.preventDefault()
            attach(files)
        }
    }
    compose.oninput = syncComposer
    compose.onkeydown = e => {
        if (isImeComposing(e) || editor.hidden) return
        if (e.key === 'Escape') {
            if (menuOpen() || keysStarted()) return
            e.preventDefault()
            e.stopPropagation()
            edit(false)
            return
        }
        if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
            e.preventDefault()
            if (!publish.disabled) publish.click()
        }
    }
    remove.onclick = () => setPendingFile(null)
    function clearDraft() {
        input.value = ''
        setPendingFile(null)
        edit(false)
    }
    find('[data-discard]').onclick = async () => {
        if (hasDraft() && !await confirm({
            title: tt('丢弃动态草稿？', 'Discard draft?'), yes: tt('丢弃', 'Discard'), danger: true,
        })) return
        clearDraft()
    }
    publish.onclick = async () => {
        if (publish.disabled) return
        pending = true
        syncComposer()
        try {
            let mediaPayload = null
            if (pendingFile) {
                if (uploadedMedia && uploadedMedia.file === pendingFile) {
                    mediaPayload = uploadedMedia.data
                } else {
                    const up = await momentsApi.uploadMedia(pendingFile, pendingFileName)
                    if (!up?.ok || !up.data || up.data.ok === false || (!up.data.image_url && !up.data.url)) {
                        said(up, tt('图片上传失败，请重试', 'Image upload failed. Please retry.'))
                        return
                    }
                    mediaPayload = up.data
                    uploadedMedia = { file: pendingFile, data: mediaPayload }
                }
            }
            const text = input.value.trim()
            const payload = {
                text,
                ...(mediaPayload ? {
                    image_url: mediaPayload.image_url || mediaPayload.url,
                    image_kind: mediaPayload.image_kind || 'image',
                    ...(mediaPayload.media_id ? { media_id: mediaPayload.media_id } : {}),
                } : {}),
            }
            if (await write('publish', payload)) {
                clearDraft()
                if (!active) canvas.scrollTop = 0
            }
        } finally {
            pending = false
            syncComposer()
        }
    }

    function openNews() {
        if (openedNews) {
            openedNews = null
            drawTop()
            return
        }
        if (!serverInteractions.length) return
        const snapshot = [...serverInteractions]
        openedNews = snapshot
        serverInteractions = []
        pendingClearInteractions = true
        lastReceipt = ''
        syncUnreadBadge()
        drawTop()
        momentsApi.read({ interactions: true }).then(res => {
            pendingClearInteractions = false
            if (disposed) return
            if (res?.ok && res.data?.ok !== false) return
            serverInteractions = snapshot
            lastReceipt = ''
            syncUnreadBadge()
            drawTop()
        })
    }

    const newsHtml = () => {
        if (active) return ''
        const items = openedNews || serverInteractions
        if (!items.length) return ''
        const capsule = `<button type="button" class="mom-news" data-news aria-expanded="${!!openedNews}">${esc(tt(`${items.length} 条新互动`, `${items.length} new`))}${icon(openedNews ? 'up' : 'down', 12)}</button>`
        if (!openedNews) return capsule
        const rows = openedNews.map(row => {
            const targetPost = posts.find(p => p.id === row.moment_id)
            const actorId = row.actor_id || ''
            const actorName = participantName(actorId, row.actor_name)
            const detail = row.kind === 'like'
                ? tt('赞了', 'liked') + ' ' + (targetPost?.text || tt('[图片]', '[Photo]'))
                : (row.text || tt('评论了你的动态', 'commented'))
            const ts = momentSeconds(row.created_at)
            return `<button type="button" data-goto="${esc(row.moment_id)}"><span class="mom-avatar">${avatar(actorId, 28)}</span>
                <span><b>${esc(actorName)}</b> ${esc(detail)}</span>${ts ? `<time>${esc(when(ts, { age: true, brief: true }))}</time>` : ''}</button>`
        }).join('')
        return capsule + `<div class="mom-news-list">${rows}</div>`
    }

    async function deleteOwn(post, comment) {
        if (!await confirm({ title: comment ? tt('删除这条评论？', 'Delete this comment?') : tt('删除这条动态？', 'Delete this moment?'),
            text: tt('不能恢复。', 'It cannot be restored.'), yes: tt('删除', 'Delete'), danger: true })) return
        write(comment ? 'delete_comment' : 'delete', { moment_id: post.id, ...(comment ? { comment_id: comment.id } : {}) })
    }

    function drawTop() {
        const authors = getUnreadMomentAuthors(posts, watermarks, { activeId: active, myId: myId() })
        const selected = active && posts.find(p => author(p) === active)
        const strip = authors.map(p => `<button type="button" data-writer="${esc(author(p))}" aria-pressed="${author(p) === active}">
            <span class="mom-avatar">${avatar(author(p), 42)}${p.unread ? '<i></i>' : ''}</span>
            <span>${esc(name(p))}</span></button>`).join('')
        top.innerHTML = newsHtml() + (strip ? `<div class="mom-unread-strip">${strip}</div>` : '')
            + (active ? `<div class="mom-author-bar"><button type="button" data-back>${icon('arrowLeft')} ${esc(tt('全部动态', 'All moments'))}</button>
                <span class="mom-avatar">${avatar(active, 24)}</span>${esc(selected ? name(selected) : participantName(active))}</div>` : '')
        compose.hidden = !!active
        find('.mom-self').innerHTML = avatar(myId(), 36)
        syncComposer()
    }

    const wide = new Set()
    feed.addEventListener('load', e => {
        const img = e.target
        if (!img.closest?.('.mom-image') || img.naturalWidth < img.naturalHeight * 1.1 || img.naturalWidth < 400) return
        wide.add(img.getAttribute('src'))
        img.parentElement.classList.add('wide')
    }, true)
    function renderPost(p) {
        const likes = list(p.likes), comments = list(p.comments), image = imageOf(p)
        const liked = p.liked_by_me ?? p.liked_by_viewer ?? likes.some(x => isMine(x.id || x.author_id || x))
        const people = likes.map(x => name({ author_id: x.id || x.author_id || x, author_name: x.name })).join(', ')
        const by = name(p)
        const lines = comments.map(c => {
            const target = comments.find(row => row.id === (c.reply_to || c.reply_to_id))
            const replyTo = c.reply_to_name || (target && name(target))
            return `<div class="mom-line"><button type="button" data-response="${esc(c.id)}"><b>${esc(name(c))}</b>`
                + (replyTo ? ` ${esc(tt('回复', 'to'))} <b>${esc(replyTo)}</b>` : '')
                + `${tt('：', ': ')}${esc(c.text)}</button>`
                + (isMine(author(c)) ? `<button type="button" data-delete="${esc(c.id)}" aria-label="${esc(tt('删除评论', 'Delete comment'))}">${icon('trash', 13)}</button>` : '') + '</div>'
        }).join('')
        const card = sharedCard('moment', p)
        const source = sourceLabel(p.source_ref)
        const stamp = [when(momentSeconds(p.created_at), { age: true })].filter(Boolean)
        const sticker = isStickerPost(p)
        const mediaHtml = image
            ? (sticker
                ? `<button type="button" class="mom-sticker"><img src="${esc(image)}" loading="lazy" alt="${esc(photoLabel())}"></button>`
                : `<button type="button" class="mom-image${wide.has(image) ? ' wide' : ''}"><img src="${esc(image)}" loading="lazy" alt="${esc(photoLabel())}"></button>`)
            : ''
        return `<article class="mom-post" data-moment="${esc(p.id)}">
            <button type="button" class="mom-avatar" data-writer="${esc(author(p))}" aria-label="${esc(by)}">${avatar(author(p), 38)}</button>
            <div class="mom-content">
                <header><button type="button" data-writer="${esc(author(p))}">${esc(by)}</button>${stamp.map(x => '<span> · ' + esc(x) + '</span>').join('')}</header>
                ${p.text ? `<div class="mom-text">${esc(p.text)}</div>` : ''}
                ${card || (source ? '<small class="mom-source">' + esc(tt('来源 · ', 'Source · ') + source) + '</small>' : '')}
                ${mediaHtml}
                <div class="mom-actions">
                    <button type="button" data-heart aria-pressed="${liked}" aria-label="${esc(tt('点赞', 'Like'))}" data-tip="${esc(people || tt('点赞', 'Like'))}">${heart}${likes.length || ''}</button>
                    <button type="button" data-reply aria-label="${esc(tt('回复', 'Reply'))}" data-tip="${esc(tt('回复', 'Reply'))}">${icon('chat', 16)}${comments.length || ''}</button>
                    ${openDirect && !isMine(author(p)) ? '<button type="button" data-direct>' + esc(tt('私聊', 'Message')) + '</button>' : ''}
                    ${isMine(author(p)) ? `<button type="button" data-delete aria-label="${esc(tt('删除动态', 'Delete moment'))}" data-tip="${esc(tt('删除动态', 'Delete moment'))}">${icon('trash', 15)}</button>` : ''}
                </div>
                ${lines ? `<div class="mom-reply-well">${lines}</div>` : ''}
            </div>
        </article>`
    }

    function parsePostNode(html) {
        if (typeof document.createElement === 'function') {
            const tpl = document.createElement('template')
            if ('content' in tpl && tpl.content) {
                tpl.innerHTML = html
                if (tpl.content.firstElementChild) return tpl.content.firstElementChild
            }
        }
        const wrap = document.createElement('div')
        wrap.innerHTML = html
        return wrap.firstElementChild
    }

    function drawFeed() {
        const visible = filterMomentsByAuthor(posts, active).slice(0, limit)
        const previous = find('.mom-reply')
        const focus = previous?.contains(document.activeElement)
        if (connected || visible.length) clearSkeleton()

        // Remove non-post sentinel elements before keyed reconciliation.
        for (const el of Array.from(feed.children)) {
            if (!el.dataset?.moment) el.remove()
        }

        if (!visible.length) {
            for (const el of Array.from(feed.children)) el.remove()
            if (connected) {
                const emptyText = active
                    ? tt('暂无该伙伴的动态', 'No moments yet')
                    : tt('暂无动态', 'No moments yet')
                const emptyNode = document.createElement('div')
                emptyNode.className = 'mom-empty'
                emptyNode.textContent = emptyText
                feed.append(emptyNode)
            }
            if (previous) { previous.remove(); reply = null }
            return
        }

        // Keyed DOM reconcile: reuse untouched <article data-moment="..."> nodes & <img> instances in place.
        const existing = new Map()
        for (const el of Array.from(feed.children)) {
            if (el.dataset?.moment) existing.set(el.dataset.moment, el)
        }
        let cursorNode = feed.firstElementChild
        for (const post of visible) {
            const id = String(post.id)
            const html = renderPost(post)
            let node = existing.get(id)
            if (!node || node._momMarkup !== html) {
                const next = parsePostNode(html)
                if (next) {
                    next._momMarkup = html
                    if (node) {
                        if (cursorNode === node) cursorNode = next
                        node.replaceWith(next)
                    }
                    node = next
                }
            }
            existing.delete(id)
            if (node && node !== cursorNode) feed.insertBefore(node, cursorNode)
            if (node) cursorNode = node.nextElementSibling
        }
        for (const stale of existing.values()) stale.remove()

        if (hasMore && cursor) {
            const moreBtn = document.createElement('button')
            moreBtn.type = 'button'
            moreBtn.className = 'mom-more'
            moreBtn.textContent = tt('加载更多', 'Load more')
            feed.append(moreBtn)
        }
        if (reply && previous) {
            const row = Array.from(feed.children).find(el => el.dataset?.moment === reply.post)
            if (row) {
                for (const extra of host.querySelectorAll('.mom-reply')) {
                    if (extra !== previous) extra.remove()
                }
                const contentEl = row.querySelector('.mom-content')
                if (contentEl && previous.parentNode !== contentEl) contentEl.append(previous)
                if (focus) previous.querySelector('input')?.focus({ preventScroll: true })
            } else {
                previous.remove()
                reply = null
            }
        }
    }

    function markAuthorRead(authorId) {
        if (!authorId || isMine(authorId)) return
        const latest = posts.find(p => author(p) === authorId)
        if (!latest) {
            if (!connected) pendingReadAuthor = authorId
            return
        }
        if (watermarks[authorId] === latest.id) return
        const hadPrev = Object.hasOwn(watermarks, authorId)
        const prevWatermark = watermarks[authorId]
        pendingWatermarks.set(authorId, latest.id)
        watermarks = { ...watermarks, [authorId]: latest.id }
        lastReceipt = ''
        syncUnreadBadge()
        drawTop()
        momentsApi.read({ author_id: authorId, last_moment_id: latest.id }).then(res => {
            if (pendingWatermarks.get(authorId) === latest.id) pendingWatermarks.delete(authorId)
            if (disposed) return
            if (res?.ok && res.data?.ok !== false) {
                if (res.data?.read_watermark_by_author && typeof res.data.read_watermark_by_author === 'object') {
                    watermarks = { ...watermarks, ...res.data.read_watermark_by_author }
                    for (const [aid, mid] of pendingWatermarks) watermarks[aid] = mid
                    lastReceipt = ''
                    syncUnreadBadge()
                    drawTop()
                }
                return
            }
            if (watermarks[authorId] === latest.id && !pendingWatermarks.has(authorId)) {
                const next = { ...watermarks }
                if (hadPrev) next[authorId] = prevWatermark
                else delete next[authorId]
                watermarks = next
                lastReceipt = ''
                syncUnreadBadge()
                drawTop()
            }
        })
    }

    let lastReceipt = ''
    function accept(result, unavailable) {
        clearSkeleton()
        // Leave a focused reply and any pending IME composition untouched on identical polls.
        const receipt = result && JSON.stringify([
            result.posts,
            result.watermarks,
            result.unreadInteractions,
            cursor,
            hasMore,
            myId(),
            app.me?.display_name || '',
            app.me?.avatar?.url || '',
            app.identities?.map(i => [i.id, i.name, avatarRevision(i)]),
        ])
        if (receipt && receipt === lastReceipt) return
        lastReceipt = receipt
        connected = !!result
        posts = result?.posts || []
        if (result?.watermarks) {
            watermarks = { ...result.watermarks }
            for (const [aid, mid] of pendingWatermarks) watermarks[aid] = mid
        }
        if (Array.isArray(result?.unreadInteractions)) {
            serverInteractions = pendingClearInteractions ? [] : [...result.unreadInteractions]
        }
        if (connected && pendingReadAuthor && active === pendingReadAuthor) {
            const toMark = pendingReadAuthor
            pendingReadAuthor = null
            markAuthorRead(toMark)
        }
        syncUnreadBadge()
        notice.textContent = ''
        if (!connected) {
            notice.textContent = unavailable ? tt('动态服务未连接', 'Moments service unavailable')
                : tt('动态加载失败', 'Could not load moments')
            const retry = document.createElement('button')
            retry.type = 'button'
            retry.textContent = tt('重试', 'Retry')
            retry.onclick = () => { retry.disabled = true; refresh() }
            notice.append(retry)
        }
        drawTop()
        drawFeed()
    }

    function dispatchOp(op, body = {}) {
        if (op === 'publish') return momentsApi.publish(body)
        if (op === 'delete') return momentsApi.remove(body.moment_id)
        if (op === 'like') return momentsApi.like(body.moment_id, body.liked)
        if (op === 'comment') return momentsApi.comment(body.moment_id, body.text, body.reply_to)
        if (op === 'delete_comment') return momentsApi.deleteComment(body.moment_id, body.comment_id)
        if (op === 'read') return momentsApi.read(body)
        return Promise.resolve({ ok: false, error: `Unknown moments op: ${op}` })
    }

    const { act, refresh: read } = momentRequests({
        moments: async () => {
            const version = ++pageVersion
            const result = await momentsApi.feed({ limit })
            if (version === pageVersion) {
                cursor = result?.next_cursor || null
                hasMore = Boolean(result?.has_more && cursor)
            }
            return result
        },
        momentsAct: (op, body) => dispatchOp(op, body),
    }, accept, { myId })

    function refresh() {
        scheduleSkeleton()
        return read()
    }
    async function nextPage() {
        if (!hasMore || !cursor || fetching) return
        fetching = true
        const version = pageVersion
        try {
            const result = await momentsApi.feed({ cursor, limit: PAGE_SIZE })
            if (version !== pageVersion) return
            if (!Array.isArray(result?.moments)) {
                said(null, tt('加载更多动态失败', 'Could not load older moments'))
                return
            }
            cursor = result.next_cursor && result.next_cursor !== cursor ? result.next_cursor : null
            hasMore = Boolean(result.has_more && cursor)
            limit += PAGE_SIZE
            accept(timeline({ ...result, moments: [...posts, ...result.moments] }, { myId: myId() }), false)
        } finally {
            fetching = false
        }
    }
    async function write(op, body) {
        try {
            const receipt = await act(op, body, JSON.stringify([op, body.moment_id || body.comment_id || '']))
            if (receipt) await refresh()
            return receipt?.data || false
        } catch (err) {
            said({ error: err.message }, tt('操作失败，请重试', 'Operation failed. Please retry.'))
            return false
        }
    }
    function direct(post) {
        if (!openDirect || isMine(author(post))) return
        openDirect(author(post))
    }
    function openAuthor(id) {
        active = id || null
        reply = null
        limit = PAGE_SIZE
        if (active) openedNews = null
        if (active) markAuthorRead(active)
        drawTop()
        drawFeed()
        canvas.scrollTop = 0
    }
    function onEvent(evt) {
        if (disposed || !evt || typeof evt !== 'object') return
        const type = String(evt.type || '')
        if (!type.startsWith('moments.') && evt.topic !== 'moments') return
        clearTimeout(sseTimer)
        sseTimer = setTimeout(() => {
            if (!disposed) refresh()
        }, 60)
    }

    canvas.onscroll = () => {
        if (canvas.scrollHeight - canvas.scrollTop - canvas.clientHeight >= 180) return
        if (filterMomentsByAuthor(posts, active).length > limit) {
            limit += PAGE_SIZE
            drawFeed()
        } else nextPage()
    }
    function closeReply() {
        const form = find('.mom-reply')
        if (!form && !reply) return false
        reply = null
        if (form) {
            form.closest('.mom-post')?.querySelector('[data-reply]')?.focus()
            form.remove()
        }
        return true
    }
    function startReply(row, post, comment) {
        const key = JSON.stringify([post.id, comment?.id])
        const previous = find('.mom-reply')
        if (previous && reply?.key === key) return previous.querySelector('input').focus()
        for (const existing of host.querySelectorAll('.mom-reply')) existing.remove()
        const form = document.createElement('form')
        form.className = 'mom-reply'
        const targetName = name(comment || post)
        const promptText = tt(`回复 ${targetName}…`, `Reply to ${targetName}…`)
        form.innerHTML = '<input maxlength="1000" aria-label="' + esc(promptText) + '" placeholder="' + esc(promptText) +
            '"><button type="submit" disabled>' + esc(tt('发送', 'Send')) + '</button>'
        row.querySelector('.mom-content').append(form)
        const field = form.querySelector('input'), send = form.querySelector('button')
        field.value = replyDrafts.get(key) || ''
        send.disabled = !field.value.trim()
        reply = { key, post: post.id }
        field.oninput = () => {
            if (field.value) replyDrafts.set(key, field.value)
            else replyDrafts.delete(key)
            send.disabled = !field.value.trim()
        }
        field.onkeydown = e => {
            if (isImeComposing(e)) return
            if (e.key === 'Escape') {
                if (menuOpen() || keysStarted()) return
                e.preventDefault()
                e.stopPropagation()
                closeReply()
            }
        }
        form.onsubmit = async e => {
            e.preventDefault()
            const draftText = field.value.trim()
            if (send.disabled || !draftText) return
            const payload = { moment_id: post.id, text: draftText }
            if (comment) payload.reply_to = comment.id
            const optimisticId = `optimistic:${Date.now()}:${Math.random().toString(36).slice(2, 7)}`
            const optimisticComment = {
                id: optimisticId,
                author_id: myId() || 'owner',
                author_name: participantName(myId()),
                text: draftText,
                ...(comment ? { reply_to: comment.id, reply_to_name: name(comment) } : {}),
            }
            const prevComments = list(post.comments)
            post.comments = [...prevComments, optimisticComment]
            lastReceipt = ''
            if (replyDrafts.get(key) === field.value) replyDrafts.delete(key)
            field.value = ''
            if (form.isConnected) { reply = null; form.remove() }
            drawFeed()
            try {
                const receipt = await act('comment', payload, JSON.stringify(['comment', post.id]))
                if (receipt && receipt.ok !== false && receipt.data?.ok !== false) {
                    const serverComment = receipt.data?.comment
                    if (serverComment && serverComment.id) {
                        post.comments = list(post.comments).map(c => (c.id === optimisticId ? serverComment : c))
                        lastReceipt = ''
                        drawFeed()
                    } else {
                        await refresh()
                    }
                    return
                }
                throw new Error(receipt?.error || tt('评论失败，请重试', 'Comment failed. Please retry.'))
            } catch (err) {
                post.comments = list(post.comments).filter(c => c.id !== optimisticId)
                lastReceipt = ''
                replyDrafts.set(key, draftText)
                drawFeed()
                const freshRow = Array.from(feed.children).find(el => el.dataset?.moment === post.id)
                if (freshRow) startReply(freshRow, post, comment)
                said({ error: err?.message }, tt('操作失败，请重试', 'Operation failed. Please retry.'))
            }
        }
        field.focus()
    }
    async function optimisticLike(row, post, hit) {
        const nextLiked = hit.getAttribute('aria-pressed') !== 'true'
        const prevLikes = [...list(post.likes)]
        const prevLikedByMe = post.liked_by_me
        const prevLikedByViewer = post.liked_by_viewer
        const me = myId() || 'owner'
        const filtered = prevLikes.filter(x => !isMine(x.id || x.author_id || x))
        const nextLikes = nextLiked
            ? [...filtered, { id: me, name: participantName(me) }]
            : filtered
        post.likes = nextLikes
        post.liked_by_me = nextLiked
        post.liked_by_viewer = nextLiked
        lastReceipt = ''
        // Update the heart button in-place so the post's own <img> stays untouched and heart bounce plays cleanly.
        const people = nextLikes.map(x => name({ author_id: x.id || x.author_id || x, author_name: x.name })).join(', ')
        hit.setAttribute('aria-pressed', String(nextLiked))
        hit.dataset.tip = people || tt('点赞', 'Like')
        hit.innerHTML = heart + (nextLikes.length || '')
        if (row) row._momMarkup = renderPost(post)
        if (nextLiked && hit.classList) {
            hit.classList.remove('is-pop')
            void hit.offsetWidth
            hit.classList.add('is-pop')
            setTimeout(() => hit.classList.remove('is-pop'), 260)
        }
        try {
            const receipt = await act('like', { moment_id: post.id, liked: nextLiked }, JSON.stringify(['like', post.id]))
            if (receipt && receipt.ok !== false && receipt.data?.ok !== false) {
                return
            }
            if (receipt === null) return
            throw new Error(receipt?.error || tt('点赞失败，请重试', 'Like failed. Please retry.'))
        } catch (err) {
            post.likes = prevLikes
            post.liked_by_me = prevLikedByMe
            post.liked_by_viewer = prevLikedByViewer
            lastReceipt = ''
            drawFeed()
            said({ error: err?.message }, tt('操作失败，请重试', 'Operation failed. Please retry.'))
        }
    }
    const postIn = row => row && posts.find(p => p.id === row.dataset.moment)
    const commentIn = (post, target) => list(post.comments).find(c => c.id === target.closest('[data-response]')?.dataset.response)
    canvas.onclick = e => {
        const hit = e.target.closest('button')
        if (!hit) return
        if (hit.matches('.mom-more')) return nextPage()
        if (hit.hasAttribute('data-back')) return openAuthor(null)
        if (hit.hasAttribute('data-news')) return openNews()
        if (hit.dataset.goto) {
            const targetId = hit.dataset.goto
            openedNews = null
            drawTop()
            const at = posts.findIndex(p => p.id === targetId)
            if (at >= limit) { limit = at + 1; drawFeed() }
            const row = Array.from(feed.children).find(el => el.dataset.moment === targetId)
            row?.scrollIntoView({ block:'center', behavior:'smooth' })
            row?.animate?.([{ background:'color-mix(in srgb, var(--ar-accent) 14%, transparent)' }, { background:'transparent' }], { duration:1200 })
            return
        }
        const id = hit.dataset.writer
        if (id) return openAuthor(active === id && top.contains(hit) ? null : id)
        const row = hit.closest('[data-moment]'), post = postIn(row)
        if (!post) return
        if (hit.matches('.shared-card')) return showSharedPreview('moment', post)
        if (hit.hasAttribute('data-direct')) return direct(post)
        if (hit.hasAttribute('data-delete')) return deleteOwn(post, list(post.comments).find(c => c.id === hit.dataset.delete))
        if (hit.hasAttribute('data-heart')) return optimisticLike(row, post, hit)
        if (hit.hasAttribute('data-reply') || hit.hasAttribute('data-response')) startReply(row, post, commentIn(post, hit))
        if (hit.matches('.mom-image, .mom-sticker')) preview(post)
    }
    function openContextMenu(e, spec, handlers, label) {
        if (!spec.length) return
        e.preventDefault()
        e.stopPropagation()
        menu(null, spec.map(it => (it === '-' ? '-' : { ...it, run: handlers[it.id] })), {
            point: { x: e.clientX, y: e.clientY },
            label,
        })
    }
    canvas.oncontextmenu = e => {
        const target = e.target && e.target.nodeType === 3 ? e.target.parentElement : e.target
        if (!target || typeof target.closest !== 'function') return
        if (target.closest('input, textarea')) return

        const unreadAvatar = target.closest('.mom-unread-strip [data-writer]')
        const postAvatar = target.closest('.mom-post > .mom-avatar')
        const avatarTrigger = unreadAvatar || postAvatar
        if (avatarTrigger) {
            const authorId = avatarTrigger.dataset.writer || ''
            if (!authorId) return
            const avatarRow = avatarTrigger.closest('[data-moment]')
            const avatarPost = postIn(avatarRow)
            const displayName = avatarPost ? name(avatarPost) : participantName(authorId)
            const spec = buildMomentContextMenuSpec({
                surface: 'avatar',
                isMine: isMine(authorId),
                canDirect: Boolean(openDirect),
            }, { tt })
            openContextMenu(e, spec, {
                view_timeline: () => openAuthor(authorId),
                open_direct: () => { if (openDirect && !isMine(authorId)) openDirect(authorId) },
            }, displayName)
            return
        }

        const row = target.closest('[data-moment]')
        const post = postIn(row)
        if (!post) return

        const mediaBtn = target.closest('.mom-image, .mom-sticker')
        const url = mediaBtn && imageOf(post)
        if (url) {
            const spec = buildMomentContextMenuSpec({ surface: 'image' }, { tt })
            openContextMenu(e, spec, {
                view_image: () => preview(post),
                copy_image: () => copyImage(url),
                save_image: () => {
                    const link = document.createElement('a')
                    link.href = url
                    link.download = imageDownloadName(post, url)
                    link.rel = 'noopener noreferrer'
                    link.style.display = 'none'
                    document.body.appendChild(link)
                    link.click()
                    link.remove()
                },
            }, photoLabel())
            return
        }

        const responseBtn = target.closest('[data-response]')
        const c = responseBtn ? commentIn(post, responseBtn) : null
        const source = c || post
        const selectionText = selectedTextWithin(responseBtn || row)
        const spec = buildMomentContextMenuSpec({
            surface: c ? 'comment' : 'post',
            text: source.text || '',
            selectedText: selectionText,
            isMine: isMine(author(source)),
            hasSharedPreview: !c && Boolean(previewQuery('moment', post)),
        }, { tt })
        const copySpec = spec.find(it => it && it.id === 'copy_text')
        openContextMenu(e, spec, {
            copy_text: () => copy(copySpec?.copyText || selectionText || source.text || ''),
            reply: () => startReply(row, post, c),
            preview_shared: () => { if (row.isConnected) showSharedPreview('moment', postIn(row)) },
            delete: () => deleteOwn(post, c),
        }, name(source))
    }
    function escape() {
        if (!editor.hidden) { edit(false); return true }
        if (closeReply()) return true
        if (openedNews) { openedNews = null; drawTop(); return true }
        if (active !== null) { openAuthor(null); return true }
        return false
    }
    drawTop()
    refresh()
    return {
        refresh, openAuthor, escape, onEvent,
        pause() {},
        dispose() {
            disposed = true
            clearTimeout(sseTimer)
            sseTimer = null
            clearSkeleton()
            revokePreviewUrl()
        },
    }
}
