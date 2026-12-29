// The objects of an agent's world as a person knows them, wherever a page names one: who said which sentence, which file, which event. What an object says of itself
// comes with the records that name it (`objects` of /api/agent/memory, by path); of one that is gone only the path is known, and it is called by where it was.
import { esc, tt, when, word } from './i18n.js'
import { on } from './ui.js'
import { objectText } from './agent_text.js'
import { participantText } from './consent.js'
import { isRemote } from './workspaces.js'

const SPOKEN = ['chat', 'group_chat', 'moments'] // where what somebody says is an object

const lastOf = (path) => path.split(/[\\/]/).filter(Boolean).at(-1) || path
const fileName = (name) => `${tt('文件', 'File')} · ${name}`
const isFile = (path) => !/^\/(App|Agent)(\/|$)/.test(path)

// By its path alone: whose conversation, which workspace, or the part of the world that it is in.
export function objectName(path) {
    const [, holder, kind, inside] = String(path || '').split('/')
    if (isFile(String(path || ''))) return fileName(lastOf(String(path || '')))
    if (holder !== 'App' || !inside) return objectText(`/${holder}/${kind || ''}`)
    const told = decodeURIComponent(inside), [platform, account] = told.split(/:(.*)/s)
    if (kind === 'chat') return account ? participantText({ platform, account }) : told
    return `${word('object', kind)} · ${kind === 'group_chat' ? account || told : kind === 'terminal' ? lastOf(told) : told}`
}

// By what it says, if that is `told`: a message by who said it and its first line, a file by its name, anything else by where it is and what it is called.
export function objectSaid(path, told) {
    if (!told) return objectName(path)
    const kind = path.split('/')[2], said = told.by && !told.file && (told.chat || SPOKEN.includes(kind)) ? `${participantText(told.by)}${tt('：', ': ')}${told.text}` : told.text
    if (told.chat && !told.file) return said
    if (told.file) return fileName(said)
    return [word('object', kind), said, kind === 'calendar' && told.time ? when(told.time) : ''].filter(Boolean).join(' · ')
}

// Whether there is a place in the app that shows it.
const isShown = (path, told) => isFile(path) || Boolean(told?.chat) || (Boolean(told) && path.startsWith('/App/calendar/')) || /^\/App\/terminal\/[^/]+$/.test(path)

// Its name, which goes to it where it can be seen. The path is only what it says when one points at it.
export function objectHtml(path, told) {
    const name = esc(objectSaid(path, told))
    if (!isShown(path, told)) return `<span class="ob" title="${esc(path)}">${name}</span>`
    const at = told ? ` data-at="${esc(JSON.stringify({ chat: told.chat, seq: told.seq, path: told.path, time: told.time }))}"` : ''
    return `<button type="button" class="ob" data-act="object-open" data-arg="${esc(path)}"${at} title="${esc(path)}">${name}</button>`
}

export function actions(app) {
    on('object-open', async (n) => {
        const path = n.dataset.arg, at = JSON.parse(n.dataset.at || '{}')
        if (at.chat) return app.openMessage(at.chat, at.seq)
        if (path.startsWith('/App/calendar/')) return app.openCalendar({ event: { identity: app.identity.id, id: at.path, start: at.time } })
        if (path.startsWith('/App/terminal/')) return app.openChat(path)
        const plain = (one) => one.toLowerCase().replaceAll('\\', '/').replace(/^\/|\/$/g, '')
        const inside = (app.workspaces || []).find((one) => one.place?.folder && !isRemote(one) && plain(path).startsWith(`${plain(one.place.folder)}/`))
        await app.openChat(inside ? inside.workspace : 'main')
        return app.openFile(path)
    })
}
