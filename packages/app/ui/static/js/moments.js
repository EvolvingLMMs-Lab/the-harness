// Moments is an owner view. Read state (including each post's unread flag)
// belongs to the host. Only composer drafts and viewport state live here.
import { agent } from './api.js'
import { avatarRevision, renderAvatarHtml } from './avatars.js'
import { sharedCard, showSharedPreview } from './shared_preview.js'
import { previewQuery, sourceLabel } from './shared_preview_logic.js'
import { openAttachmentPreview } from './attachments.js'
import { tt, esc, when } from './i18n.js'
import { icon } from './icons.js'
import { prefs } from './prefs.js'
import { confirm, copy, copyImage, ic, menu, said, MODAL_OVERLAY_SELECTOR } from './ui.js'
import {
    filterMomentsByAuthor, getUnreadMomentAuthors, interactions, isOwner, momentImage, momentRequests, momentSeconds, timeline, directReceipt, unreadOf,
} from './moments_logic.js'

const PAGE_SIZE = 24
const heart = '<svg viewBox="0 0 24 24" width="17" height="17" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 21 3.7 13a6 6 0 0 1 8.3-8.6A6 6 0 0 1 20.3 13Z"/></svg>'
const list = items => Array.isArray(items) ? items.filter(Boolean) : []
const author = p => p.author_id
const imageOf = p => momentImage(p.media, location.origin)
const photoLabel = () => tt('配图', 'Photo')

function preview(post) {
    openAttachmentPreview([{ name: photoLabel(), mime: list(post.media)[0]?.mime || 'image/png', url: imageOf(post) }])
    const dialog = document.querySelector('dialog.att-lightbox[open]')
    const toolbar = dialog?.querySelector('.lb-zoom-bar')
    if (!toolbar) return
    const rotate = document.createElement('button')
    rotate.type = 'button'
    rotate.className = 'lb-zbtn'
    rotate.setAttribute('aria-label', tt('旋转', 'Rotate'))
    rotate.innerHTML = icon('retry', 14)
    let angle = 0
    rotate.onclick = () => {
        const img = dialog.querySelector('.lb-img')
        if (img) img.style.rotate = ((angle += 90) % 360) + 'deg'
    }
    toolbar.append(rotate)
    dialog.addEventListener('close', () => rotate.remove(), { once: true })
}

// The desktop JSON route allows 1 MiB, including Base64 and the caption: a larger picture is drawn smaller.
const MAX_PICTURE = 750 * 1024
async function fitted(file) {
    let blob = file
    if (file.size > MAX_PICTURE) {
        const source = await createImageBitmap(file)
        for (let side = 1920; ; side = Math.round(side * .75)) {
            const k = Math.min(1, side / Math.max(source.width, source.height)), canvas = document.createElement('canvas')
            canvas.width = Math.round(source.width * k)
            canvas.height = Math.round(source.height * k)
            const ctx = canvas.getContext('2d')
            ctx.fillStyle = '#fff'
            ctx.fillRect(0, 0, canvas.width, canvas.height)
            ctx.drawImage(source, 0, 0, canvas.width, canvas.height)
            blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', .85))
            if (!blob) throw new Error('Unable to encode the picture')
            if (blob.size <= MAX_PICTURE) break
        }
    }
    return new Promise((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => resolve(reader.result)
        reader.onerror = () => reject(reader.error)
        reader.readAsDataURL(blob)
    })
}

export function mountMoments(app, host, { onUnread, openDirect } = {}) {
    const publishing = tt('发布', 'Publish')
    const prompt = tt('此刻想记点什么…', 'What’s on your mind?')
    host.innerHTML = `<section class="mom-canvas" aria-label="${esc(tt('动态', 'Moments'))}">
        <div class="mom-stream-col">
            <div data-mom-top></div>
            <section class="mom-compose">
                <span class="mom-avatar mom-self"></span>
                <div class="mom-box">
                    <button type="button" class="mom-prompt"></button>
                    <div class="mom-editor"><div>
                    <textarea rows="3" maxlength="2000" placeholder="${esc(prompt)}" aria-label="${esc(prompt)}"></textarea>
                    <div class="mom-preview" hidden><img alt="${esc(photoLabel())}">${ic('close', tt('移除图片', 'Remove image'), { attrs: 'data-remove-photo' })}</div>
                    <div class="mom-controls">
                        <button type="button" class="btn quiet" data-discard>${esc(tt('取消', 'Cancel'))}</button>
                        <button type="button" class="btn" data-publish disabled>${esc(publishing)}</button>
                    </div>
                    </div></div>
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
    const start = find('.mom-prompt'), publish = find('[data-publish]')
    const picker = find('input[type=file]'), input = find('textarea')
    const photo = find('.mom-preview img'), remove = find('[data-remove-photo]')
    const drafts = new Map()
    let replyDrafts = new Map()
    const inView = () => app.view === 'moments' && !document.hidden && canvas.getClientRects().length
        && !document.querySelector(MODAL_OVERLAY_SELECTOR)
    // What is loaded of everybody's timeline, and of that of the one author who is open (`active`). `limit` is how much of it
    // to read, `cursor` where it goes on, null when there is no more.
    const blank = () => ({ posts: [], limit: PAGE_SIZE, cursor: null })
    let all = blank(), one = blank(), active = null, reply = null
    const shown = () => active ? one : all
    const postOf = id => shown().posts.find(p => p.id === id)
    let connected = false, pending = false, picture = '', imageVersion = 0, reading = false
    const identity = id => app.identities?.find(i => i.id === id)
    const name = item => isOwner(author(item))
        ? app.ownerProfile?.owner_name || item.author_name || tt('我', 'Me')
        : identity(author(item))?.name || item.author_name || author(item)
    const avatar = (id, size) => isOwner(id)
        ? `<span class="mom-monogram">${esc(Array.from(name({ author_id: id }))[0])}</span>`
        : renderAvatarHtml(identity(id) || { id }, { size })

    function syncComposer() {
        start.textContent = input.value.trim() || (picture ? tt('[图片]', '[Photo]') : prompt)
        publish.disabled = !connected || pending || reading || !(picture || input.value.trim())
        for (const el of [input, find('[data-discard]'), remove, find('[data-photo]')]) el.disabled = pending
    }
    const editing = () => compose.classList.contains('open')
    function edit(open) {
        compose.classList.toggle('open', open)
        syncComposer()
        if (open) input.focus()
        else if (!compose.hidden) start.focus({ preventScroll: true })
    }
    function setPicture(uri) {
        ++imageVersion
        reading = false
        picture = uri
        photo.parentElement.hidden = !uri
        if (uri) photo.src = uri
        else photo.removeAttribute('src')
        syncComposer()
    }
    function attach(files) {
        if (pending || !files?.length) return
        const file = files[0]
        if (files.length !== 1 || !/^image\/(png|jpeg|webp|gif)$/i.test(file.type)) {
            said(null, tt('请选择一张 PNG、JPEG、GIF 或 WebP 图片', 'Choose one PNG, JPEG, GIF or WebP image'))
            return
        }
        const version = ++imageVersion
        reading = true
        edit(true)
        fitted(file).then(uri => { if (imageVersion === version) setPicture(uri) }, () => {
            if (imageVersion !== version) return
            reading = false
            syncComposer()
            said(null, tt('无法读取图片', 'Could not read image'))
        })
    }
    start.onclick = () => edit(true)
    find('[data-photo]').onclick = () => { edit(true); picker.click() }
    picker.onchange = () => { attach(picker.files); picker.value = '' }
    compose.ondragover = e => e.preventDefault()
    compose.ondrop = e => { e.preventDefault(); attach(e.dataTransfer.files) }
    compose.onpaste = e => {
        if (e.clipboardData?.files.length) { e.preventDefault(); attach(e.clipboardData.files) }
    }
    compose.oninput = syncComposer
    compose.onkeydown = e => {
        if (e.key === 'Escape' && !e.isComposing && editing()) {
            e.preventDefault()
            e.stopPropagation()
            edit(false)
        }
    }
    remove.onclick = () => setPicture('')
    function clearDraft() {
        input.value = ''
        setPicture('')
        edit(false)
    }
    find('[data-discard]').onclick = async () => {
        const view = ownerView
        if ((input.value || picture || reading) && !await confirm({
            title: tt('丢弃动态草稿？', 'Discard draft?'), yes: tt('丢弃', 'Discard'), danger: true,
        })) return
        if (view === ownerView) clearDraft()
    }
    publish.onclick = async () => {
        if (publish.disabled) return
        const view = ownerView
        pending = true
        syncComposer()
        const payload = { text: input.value.trim(), source_ref: null, media: picture ? [{ kind: 'image', uri: picture }] : [] }
        try {
            if (await write('publish', payload)) {
                if (view !== ownerView) {
                    const saved = drafts.get(view)
                    if (saved) Object.assign(saved, { text:'', picture:'', expanded:false })
                    return
                }
                clearDraft()
                if (!active) canvas.scrollTop = 0
            }
        } finally {
            pending = false
            syncComposer()
        }
    }

    // What is new since the owner last looked: the capsule on top, and the mark on the rail.
    let news = [], opened = null
    const looked = () => prefs.get('moments.looked', null)
    function look() {
        const before = looked(), { posts } = all, rows = interactions(posts)
        // Nothing was looked at yet on this computer: what is already there is not news.
        const known = new Set(before?.known || rows.map(row => row.key))
        news = rows.filter(row => !known.has(row.key))
        const here = inView(), newest = Math.max(before?.until || 0, ...posts.map(p => momentSeconds(p.created_at)))
        const until = here ? newest : before?.until || 0
        if (!before || until !== before.until) prefs.set('moments.looked', { known:[...known], until })
        onUnread?.(posts.filter(p => p.unread && !isOwner(author(p)) && momentSeconds(p.created_at) > until).length + news.length)
    }
    function openNews() {
        if (opened) return closeNews()
        opened = news
        prefs.set('moments.looked', { ...looked(), known:interactions(all.posts).map(row => row.key) })
        look()
        drawTop()
    }
    // The list goes by itself once it was looked at: one was gone to, the rest of the page was used, or the list was scrolled past.
    function closeNews() {
        if (!opened) return false
        opened = null
        drawTop()
        return true
    }
    const newsHtml = () => active ? '' : (news.length || opened ? `<button type="button" class="mom-news" data-news aria-expanded="${!!opened}">${esc(tt(`${(opened || news).length} 条新互动`, `${(opened || news).length} new`))}${icon(opened ? 'up' : 'down', 12)}</button>` : '')
        + (opened ? `<div class="mom-news-list">${opened.map(row => `<button type="button" data-goto="${esc(row.post.id)}"><span class="mom-avatar" data-author="${esc(row.author_id)}">${avatar(row.author_id, 28)}</span>
            <span><b>${esc(name(row))}</b> ${esc(row.kind === 'like' ? tt('赞了', 'liked') + ' ' + (row.post.text || tt('[图片]', '[Photo]')) : row.text)}</span>${row.time ? `<time>${esc(when(row.time, { age: true, brief: true }))}</time>` : ''}</button>`).join('')}</div>` : '')
    async function deleteOwn(post, comment) {
        if (!await confirm({ title: comment ? tt('删除这条评论？', 'Delete this comment?') : tt('删除这条动态？', 'Delete this moment?'),
            text: tt('不能恢复。', 'It cannot be restored.'), yes: tt('删除', 'Delete'), danger: true })) return
        write(comment ? 'delete_comment' : 'delete', { moment_id: post.id, ...(comment ? { comment_id: comment.id } : {}) })
    }

    function drawTop() {
        const authors = getUnreadMomentAuthors(all.posts, active)
        const selected = active && [...one.posts, ...all.posts].find(p => author(p) === active)
        const strip = authors.map(p => `<button type="button" data-writer="${esc(author(p))}" aria-pressed="${author(p) === active}">
            <span class="mom-avatar">${avatar(author(p), 42)}${p.unread ? '<i></i>' : ''}</span>
            <span>${esc(name(p))}</span></button>`).join('')
        top.innerHTML = newsHtml() + (strip ? `<div class="mom-unread-strip">${strip}</div>` : '')
            + (active ? `<div class="mom-author-bar"><button type="button" data-back>${icon('arrowLeft')} ${esc(tt('全部动态', 'All moments'))}</button>
                <span class="mom-avatar" data-author="${esc(active)}">${avatar(active, 24)}</span>${esc(selected ? name(selected) : identity(active)?.name || active)}</div>` : '')
        compose.hidden = !!active
        find('.mom-self').innerHTML = avatar('owner', 36)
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
        const liked = p.liked_by_viewer ?? likes.some(x => isOwner(x.id || x.author_id || x))
        const people = likes.map(x => name({ author_id: x.id || x.author_id || x, author_name: x.name })).join(', ')
        const by = name(p)
        const lines = comments.map(c => {
            const target = comments.find(row => row.id === (c.reply_to_id || c.reply_to))
            const replyTo = c.reply_to_name || (target && name(target))
            return `<div class="mom-line"><button type="button" data-response="${esc(c.id)}"><b>${esc(name(c))}</b>`
                + (replyTo ? ` ${esc(tt('回复', 'to'))} <b>${esc(replyTo)}</b>` : '')
                + `${tt('：', ': ')}${esc(c.text)}</button>`
                + (isOwner(author(c)) ? `<button type="button" data-delete="${esc(c.id)}" aria-label="${esc(tt('删除评论', 'Delete comment'))}">${icon('trash', 13)}</button>` : '') + '</div>'
        }).join('')
        const card = sharedCard('moment', p)
        const source = sourceLabel(p.source_ref)
        return `<article class="mom-post" data-moment="${esc(p.id)}">
            <button type="button" class="mom-avatar" data-writer="${esc(author(p))}" aria-label="${esc(by)}">${avatar(author(p), 38)}</button>
            <div class="mom-content">
                <header><button type="button" data-writer="${esc(author(p))}" title="${esc(by)}">${esc(by)}</button><span>· ${esc(when(momentSeconds(p.created_at), { age: true }))}</span></header>
                ${p.text ? `<div class="mom-text">${esc(p.text)}</div>` : ''}
                ${card || (source ? '<small class="mom-source">' + esc(tt('来源 · ', 'Source · ') + source) + '</small>' : '')}
                ${image ? `<button type="button" class="mom-image${wide.has(image) ? ' wide' : ''}"><img src="${esc(image)}" loading="lazy" alt="${esc(photoLabel())}"></button>` : ''}
                <div class="mom-actions">
                    <button type="button" data-heart aria-pressed="${liked}" aria-label="${esc(tt('点赞', 'Like'))}" title="${esc(people)}">${heart}${likes.length || ''}</button>
                    <button type="button" data-reply aria-label="${esc(tt('回复', 'Reply'))}">${icon('chat', 16)}${comments.length || ''}</button>
                    ${openDirect && !isOwner(author(p)) ? '<button type="button" data-direct>' + esc(tt('私聊', 'Message')) + '</button>' : ''}
                    ${isOwner(author(p)) ? `<button type="button" data-delete aria-label="${esc(tt('删除动态', 'Delete moment'))}">${icon('trash', 15)}</button>` : ''}
                </div>
                ${lines ? `<div class="mom-reply-well">${lines}</div>` : ''}
            </div>
        </article>`
    }

    function drawFeed() {
        const { posts, cursor } = shown()
        const previous = find('.mom-reply')
        const focus = previous?.contains(document.activeElement)
        feed.innerHTML = posts.map(renderPost).join('')
        if (!posts.length && connected) {
            feed.innerHTML = '<div class="mom-empty">' + esc(tt('空', 'Empty')) + '</div>'
        }
        if (cursor) feed.insertAdjacentHTML('beforeend', '<button type="button" class="mom-more">' + esc(tt('加载更多', 'Load more')) + '</button>')
        if (reply && previous) {
            const row = Array.from(feed.children).find(el => el.dataset.moment === reply.post)
            row?.querySelector('.mom-content').append(previous)
            if (focus && row) previous.querySelector('input').focus({ preventScroll: true })
            if (!row) reply = null
        }
    }

    let lastReceipt = ''
    function accept(result, unavailable) {
        // Leave a focused reply and any pending IME composition untouched on identical polls.
        const receipt = result && JSON.stringify([result, one, all.cursor, app.identities?.map(i => [i.name, avatarRevision(i)])])
        if (receipt && receipt === lastReceipt) return
        lastReceipt = receipt
        connected = !!result
        all.posts = result?.posts || []
        if (connected) look()
        else onUnread?.(0)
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
    let pageVersion = 0, fetching = false
    let ownerView = app.identity?.id
    const { act, refresh: read } = momentRequests({
        moments: async () => {
            const version = ++pageVersion, id = active
            const [result, its] = await Promise.all([agent.moments(ownerView, { limit: all.limit }),
                id && agent.moments(ownerView, { author_id: id, limit: one.limit })])
            if (version === pageVersion) {
                all.cursor = result?.cursor || null
                const read = id && timeline(its)
                if (read) Object.assign(one, { posts: read.posts, cursor: its.cursor || null })
            }
            return result
        },
        momentsAct: (op, body) => agent.momentsAct(op, { ...body, identity:ownerView }),
    }, accept)
    function refresh() {
        if (ownerView !== app.identity?.id) {
            drafts.set(ownerView, { text:input.value, picture, expanded:editing(), replies:replyDrafts })
            ownerView = app.identity?.id
            const saved = drafts.get(ownerView)
            drafts.delete(ownerView)
            input.value = saved?.text || ''
            setPicture(saved?.picture || '')
            compose.classList.toggle('open', !!saved?.expanded)
            replyDrafts = saved?.replies || new Map()
            active = reply = null
            connected = false
            canvas.scrollTop = 0
            lastReceipt = ''
            seen.clear()
            all = blank()
            one = blank()
            feed.replaceChildren()
            drawTop()
        }
        if (connected && inView()) look()
        return read().then(markRead)
    }
    async function nextPage() {
        const view = shown()
        if (!view.cursor || fetching) return
        fetching = true
        const version = pageVersion
        try {
            const result = await agent.moments(ownerView, { before: view.cursor, limit: PAGE_SIZE, ...(active ? { author_id: active } : {}) })
            if (version !== pageVersion) return
            if (!Array.isArray(result?.moments)) {
                said(null, tt('加载更多动态失败', 'Could not load older moments'))
                return
            }
            view.posts = timeline({ moments: [...view.posts, ...result.moments] }).posts
            view.cursor = result.cursor !== view.cursor ? result.cursor : null
            view.limit += PAGE_SIZE
            if (view === all) look()
            drawTop()
            drawFeed()
            markRead()
        } finally {
            fetching = false
        }
    }
    async function write(op, body) {
        try {
            const receipt = await act(op, body, JSON.stringify([ownerView, op, body.moment_id || body.moment_ids]))
            if (receipt) await refresh()
            return receipt?.data || false
        } catch (err) {
            said({ error: err.message }, tt('操作失败，请重试', 'Operation failed. Please retry.'))
            return false
        }
    }
    function direct(post) {
        const receipt = directReceipt(postOf(post.id))
        if (!openDirect || !receipt) return
        openDirect(receipt.peer_id, receipt)
    }
    function openAuthor(id) {
        active = id || null
        reply = opened = null
        // what is loaded of it already is there at once, and the rest of it when it was read
        one = { ...blank(), posts: active ? filterMomentsByAuthor(all.posts, active) : [] }
        drawTop()
        drawFeed()
        canvas.scrollTop = 0
        if (active) { markRead(); read().then(markRead) }
    }
    // To look at the timeline of one author is to have seen it up to its newest. `seen`: what the host is being told of.
    const seen = new Set()
    function markRead() {
        if (!active || !inView() || ownerView !== app.identity?.id) return
        const ids = unreadOf(one.posts, active).filter(id => !seen.has(id)), view = ownerView
        if (!ids.length) return
        for (const id of ids) seen.add(id)
        write('mark_read', { moment_ids: ids }).finally(() => { if (view === ownerView) for (const id of ids) seen.delete(id) })
    }
    const overlay = new MutationObserver(markRead)
    for (const layer of document.querySelectorAll('.pg-layer, .pg-settings')) {
        overlay.observe(layer, { attributes:true, attributeFilter:['class'] })
    }
    document.addEventListener('visibilitychange', markRead)
    canvas.onscroll = () => {
        if (opened && find('.mom-news-list').getBoundingClientRect().bottom < canvas.getBoundingClientRect().top) closeNews()
        if (canvas.scrollHeight - canvas.scrollTop - canvas.clientHeight < 180) nextPage()
    }
    function startReply(row, post, comment) {
        const draftsForView = replyDrafts
        const key = JSON.stringify([post.id, comment?.id])
        const previous = find('.mom-reply')
        if (previous && reply?.key === key) return previous.querySelector('input').focus()
        previous?.remove()
        const form = document.createElement('form')
        form.className = 'mom-reply'
        const prompt = tt('回复 ', 'Reply to ') + name(comment || post)
        form.innerHTML = '<input maxlength="1000" aria-label="' + esc(prompt) + '" placeholder="' + esc(prompt) +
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
            if (e.isComposing) return
            if (e.key === 'Escape') {
                e.preventDefault()
                e.stopPropagation()
                reply = null
                form.closest('.mom-post')?.querySelector('[data-reply]')?.focus()
                form.remove()
            }
        }
        form.onsubmit = async e => {
            e.preventDefault()
            if (send.disabled || !field.value.trim()) return
            const payload = { moment_id: post.id, text: field.value.trim() }
            if (comment) payload.reply_to_id = comment.id
            field.disabled = send.disabled = true
            if (await write('comment', payload)) {
                if (draftsForView.get(key) === field.value) draftsForView.delete(key)
                if (form.isConnected) { reply = null; form.remove() }
            } else {
                field.disabled = send.disabled = false
                field.focus()
            }
        }
        field.focus()
    }
    const postIn = row => row && postOf(row.dataset.moment)
    const commentIn = (post, target) => list(post.comments).find(c => c.id === target.closest('[data-response]')?.dataset.response)
    canvas.onclick = e => {
        const hit = e.target.closest('button')
        if (!e.target.closest('[data-news], .mom-news-list')) closeNews()
        if (!hit) return
        if (hit.matches('.mom-more')) return nextPage()
        if (hit.hasAttribute('data-back')) return openAuthor(null)
        if (hit.hasAttribute('data-news')) return openNews()
        if (hit.dataset.goto) {
            closeNews()
            const row = Array.from(feed.children).find(el => el.dataset.moment === hit.dataset.goto)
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
        if (hit.hasAttribute('data-heart')) write('like', { moment_id: post.id, liked: hit.getAttribute('aria-pressed') !== 'true' })
        if (hit.hasAttribute('data-reply') || hit.hasAttribute('data-response')) startReply(row, post, commentIn(post, hit))
        if (hit.matches('.mom-image')) preview(post)
    }
    // The face of somebody: their timeline, and the conversation with them.
    function personMenu(e, id) {
        const items = []
        if (id !== active) items.push({ label: tt('查看单人时间线', 'View timeline'), icon: 'user', run: () => openAuthor(id) })
        if (openDirect && !isOwner(id)) items.push({ label: tt('发消息', 'Message'), icon: 'chat', run: () => openDirect(id) })
        e.preventDefault()
        const theirs = all.posts.find(p => author(p) === id)
        if (items.length) menu(null, items, { point: { x: e.clientX, y: e.clientY }, label: name(theirs || { author_id: id }) })
    }
    canvas.oncontextmenu = e => {
        const face = e.target.closest('.mom-avatar, .mom-unread-strip button')
        const whose = face?.dataset.author || face?.closest('[data-writer]')?.dataset.writer
        if (whose) return personMenu(e, whose)
        const row = e.target.closest('[data-moment]')
        const post = postIn(row)
        if (!post || e.target.closest('input')) return
        const c = commentIn(post, e.target), source = c || post
        const url = e.target.closest('.mom-image') && imageOf(post)
        const items = []
        if (url) {
            items.push({ label: tt('查看图片', 'View image'), icon: 'image', run: () => preview(post) },
                { label: tt('复制图片', 'Copy image'), icon: 'copy', run: () => copyImage(url) },
                { label: tt('保存图片', 'Save image'), icon: 'download', run: () => {
                    const link = document.createElement('a')
                    link.href = url
                    link.download = 'moment'
                    link.click()
                } })
        } else {
            if (source.text) items.push({ label: tt('复制', 'Copy'), icon: 'copy', run: () => copy(source.text) })
            items.push({ label: tt('回复', 'Reply'), run: () => startReply(row, post, c) })
            items.push({ label: tt('查看单人时间线', 'View timeline'), run: () => openAuthor(author(source)) })
            if (!c && previewQuery('moment', post)) items.push({
                label: tt('预览共享文件', 'Preview shared file'), icon: 'file',
                run: () => { if (row.isConnected) showSharedPreview('moment', postIn(row)) },
            })
            if (openDirect && !c && !isOwner(author(post))) items.push({
                label: tt('发消息', 'Message'), icon: 'chat', run: () => direct(post),
            })
            if (isOwner(author(source))) items.push('-', { label: tt('删除', 'Delete'), icon: 'trash', danger: true, run: () => deleteOwn(post, c) })
        }
        e.preventDefault()
        menu(null, items, { point: { x: e.clientX, y: e.clientY }, label: name(source) })
    }
    drawTop()
    refresh()
    return {
        refresh, openAuthor, leave: closeNews,
        // Esc: the list of what is new, then the timeline of one author.
        escape() {
            if (!inView()) return false
            if (closeNews()) return true
            if (!active) return false
            openAuthor(null)
            return true
        },
        dispose() {
            overlay.disconnect()
            document.removeEventListener('visibilitychange', markRead)
        },
    }
}
