// What the messages page sends besides words: a sticker, a wave, and messages passed on.
import { esc, tt } from './i18n.js'
import { dialog, closeDialog, el, overlayHost } from './ui.js'
import { icon } from './icons.js'

const EMOJI = ['😀','😄','😅','🥹','🤔','😮','🥳','🤗','👍','🙏','👏','🙌','🎉','🍀','✨','❤️','☕','🌙']
export const REACTIONS = ['👍','❤️','😂','😮','🎉']
const STICKERS = [
    ['aqing_ok','好的','OK'], ['aqing_tea','喝茶','Tea'], ['mika_sparkle','开心','Yay'],
    ['mika_sleepy','困了','Sleepy'], ['mika_coffee_oops','洒了','Oops'], ['bloo_hug','抱抱','Hug'],
    ['mochi_pat','贴贴','Pat'], ['neon_peek','偷看','Peek'], ['neon_ship','完成','Done'],
]
const PREFIX = 'sticker-'
// As a picture it is called what it is, not by the name of its file.
export const stickerPicture = file => ({ ...file, name:tt('表情', 'Sticker') + '.webp' })
export const isSticker = file => !!file && String(file.name || '').startsWith(PREFIX) && /\.webp$/.test(file.name)

// A wave is a message of its own, so the partner reads it like any other; the page shows it as a line.
// The second is what it said before, in conversations that hold it.
const WAVES = ['👋 向你挥了挥手', '👋 拍了拍你']
export const WAVE = WAVES[0]
// In a room one can be to a member: it begins with that mention.
const waved = text => { const [, to = '', words] = String(text || '').match(/^(?:@([\w-]+) )?(.*)$/s); return WAVES.includes(words) ? { to } : null }
export const isWave = m => !!waved(m.text)
// Who waved to whom, in the words of the list and of the conversation. `t`: the conversation; `nameOf`: of a message's sender.
export function waveText(m, t, nameOf) {
    const { to } = waved(m.text), name = to && nameOf({ sender:to }), everyone = t.group && !to
    if (m.mine) return everyone ? tt('你向大家挥了挥手', 'You waved to everyone') : tt(`你向${name || t.name}挥了挥手`, `You waved to ${name || t.name}`)
    const who = nameOf(m)
    return everyone ? tt(`${who}向大家挥了挥手`, `${who} waved to everyone`)
        : to && to !== 'owner' ? tt(`${who}向${name}挥了挥手`, `${who} waved to ${name}`) : tt(`${who}向你挥了挥手`, `${who} waved to you`)
}

const base64 = blob => new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result.split(',')[1])
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(blob)
})
export const filePayload = async file => ({ name:file.name, type:file.type, data:await base64(file) })

export async function stickerFile(id) {
    const r = await fetch(`/static/app/stickers/${id}.webp`)
    if (!r.ok) throw new Error(tt('贴纸加载失败', 'Unable to load the sticker'))
    return new File([await r.blob()], `${PREFIX}${id}.webp`, { type:'image/webp' })
}

let closePanel = null
export function pickExpression(anchor, { stickers, onEmoji, onSticker }) {
    if (closePanel) return closePanel()
    const panel = el('div', 'menu tk-express')
    panel.setAttribute('role', 'dialog')
    panel.setAttribute('aria-label', tt('表情', 'Emoji'))
    panel.innerHTML = `<div class="tk-emoji">${EMOJI.map(e => `<button type="button" data-emoji="${e}">${e}</button>`).join('')}</div>`
        + (stickers ? `<div class="tk-stickers">${STICKERS.map(([id, zh, en]) =>
            `<button type="button" data-sticker="${id}" aria-label="${esc(tt(zh, en))}" title="${esc(tt(zh, en))}"><img src="/static/app/stickers/${id}.webp" alt="" loading="lazy"></button>`).join('')}</div>` : '')
    ;(overlayHost() || document.body).append(panel)
    const at = anchor.getBoundingClientRect()
    panel.style.left = Math.max(6, Math.min(innerWidth - panel.offsetWidth - 6, at.left)) + 'px'
    panel.style.bottom = innerHeight - at.top + 6 + 'px'
    const outside = e => { if (!panel.contains(e.target) && !anchor.contains(e.target)) closePanel?.() }
    const escape = e => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closePanel?.(); anchor.focus() } }
    closePanel = () => {
        closePanel = null
        document.removeEventListener('pointerdown', outside, true)
        document.removeEventListener('keydown', escape, true)
        panel.remove()
    }
    document.addEventListener('pointerdown', outside, true)
    document.addEventListener('keydown', escape, true)
    panel.onclick = e => {
        const b = e.target.closest('button')
        if (!b) return
        if (b.dataset.emoji) return onEmoji(b.dataset.emoji)
        closePanel()
        onSticker(b.dataset.sticker)
    }
}

// The words of several messages as one: who said each, in order.
export const mergedText = (messages, nameOf) => messages.map(m =>
    `${nameOf(m)}: ${m.text || (m.files || []).map(f => `[${f.name}]`).join(' ')}`.trim()).join('\n')

// Where to, a note, and one by one or as one message. Resolves to {targets, note, merged} or null.
export function forwardDialog({ threads, count, picture, textOnly }) {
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
