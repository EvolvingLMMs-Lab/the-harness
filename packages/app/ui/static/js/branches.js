// A branch of the conversation with the agent: it begins from one of the messages there, has what was said up to that, and goes on by itself. Before
// something is said in it the host has none: it is known by the message then, and the host gives what was said until there.
import { tt } from './i18n.js'
import { isWorkspace } from './workspaces.js'

const FROM = 'branch:'

export const isDraft = (chat) => typeof chat === 'string' && chat.startsWith(FROM)
// Whether the person says something there: in the conversation with the agent, a branch of it, or the window of a workspace.
export const isOwn = (app, chat = app.chat) => chat === 'main' || isWorkspace(chat) || isDraft(chat)
    || ((app.chats || []).find((c) => c.chat === chat) || (app.meta || {})[chat] || {}).kind === 'branch'

export const draftOf = (messageId) => FROM + messageId

// What the message field begins with in a branch from this message. One that the person sent is not part of the branch: it is there to be sent again, changed.
export const draftText = (r) => (r.event === 'user' ? { text: r.text || '', files: (r.files || []).map((f) => ({ ...f, state: 'done' })) } : { text: '', files: [] })

export const titleOf = (c) => (c.chat === 'main' ? tt('主对话', 'Main') : c.branched && isDraft(c.chat) ? fromLabel(c.branched) : c.title || (isDraft(c.chat) ? '' : c.chat))
export const fromLabel = (branched) => tt(`分支自 ${titleOf(branched)}`, `Branched from ${titleOf(branched)}`)
export const countLabel = (n) => tt(`${n} 个分支`, n === 1 ? '1 branch' : `${n} branches`)
export const branchLabel = () => tt('从这里分支', 'Branch from here')

// The branches from each message, by its id. `meta` is that of the conversation, as the host gives it.
export function byMessage(meta) {
    const found = new Map()
    for (const one of (meta && meta.branches) || []) found.set(one.id, [...(found.get(one.id) || []), one])
    return found
}

// Where among rows with a `seq` (none for what the host has not yet) the line belongs that says what the branch is from: before the first that was said in it.
// -1 if that is not among those that are loaded, as there are earlier ones (`more`).
export function lineAt(seqs, branched, more = false) {
    if (!branched) return -1
    const at = seqs.findIndex((seq) => seq == null || seq > branched.after)
    if (at < 0) return seqs.length || !more ? seqs.length : -1
    return at === 0 && more ? -1 : at
}
