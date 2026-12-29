// The workspaces of the Terminal in the open agent's world, as the page names them. The window of one is drawn like a
// conversation, and what is kept for each conversation (drafts, reading positions, what was read) is kept for it by its
// path. What is said there goes to the main conversation, about the workspace.
import { word } from './i18n.js'

export const isWorkspace = (chat) => typeof chat === 'string' && chat.startsWith('/')

// Where the messages of a window are, as the host takes it.
export const at = (chat) => (isWorkspace(chat) ? { chat: 'main', about: chat } : { chat })

export const isRemote = (row) => !!(row && row.place && row.place.ssh)

// Where it is: a path here, or a machine and a path there.
export const there = (machine, port, folder) => `SSH · ${machine}${port ? `:${port}` : ''} · ${folder}`
export function whereOf(row) {
    const { folder, ssh } = (row && row.place) || {}
    return ssh ? there(ssh.target, ssh.port, ssh.folder) : folder || ''
}

// The name in a path, for a workspace of which nothing else is known here.
export function nameOf(path) {
    let place = String(path || '').split('/').pop()
    try { place = decodeURIComponent(place) } catch { /* as it is */ }
    return place.split('/').filter(Boolean).pop() || place
}

// How it is, in a word: a command is running there, or it is connected or not. `stateText` is that where only what is wrong is said.
export const stateOf = (row) => word('workspace', row.running ? 'running' : row.state)
export const stateText = (row) => (row && row.state === 'disconnected' ? stateOf(row) : '')

// What became of a command, in a word.
export const became = (command) => (command.by ? word('command', 'by itself') : word('command', command.state, { code: command.exit_code }))

// The rows in the order this window keeps; those it has no place for follow, as the host gives them.
export function ordered(rows, order) {
    const place = new Map((Array.isArray(order) ? order : []).map((path, i) => [path, i]))
    const of = (row) => place.get(row.workspace) ?? Infinity
    return [...(rows || [])].sort((a, b) => (of(a) === of(b) ? 0 : of(a) - of(b)))
}

// `all` with `dragged` before or after `target`, of which only `visible` are seen; those that are not keep their places.
// null if nothing changes.
export function reorder(all, visible, dragged, target, position = 'before') {
    if (!dragged || !target || dragged === target || !visible.includes(dragged) || !visible.includes(target)) return null
    const next = visible.filter((path) => path !== dragged)
    next.splice(next.indexOf(target) + (position === 'after' ? 1 : 0), 0, dragged)
    if (next.every((path, i) => path === visible[i])) return null
    const seen = new Set(visible)
    let cursor = 0
    return all.map((path) => (seen.has(path) ? next[cursor++] : path))
}

export function moveBy(all, visible, path, delta) {
    const at = visible.indexOf(path), target = visible[at + delta]
    return at < 0 || !delta || !target ? null : reorder(all, visible, path, target, delta < 0 ? 'before' : 'after')
}

// When its commands have to be read again: one began or was over.
export const commandsStamp = (row) => (row ? `${row.running}/${row.last_command}` : '')
