import { tt, when, word } from './i18n.js'
import { WORDS } from './words.js'

// Why the agent takes nothing now or its model does not execute: `state` and `problem` of /api/agent/life and
// /api/agent/chat, in one name. Empty while it runs. How its model ended last is over once another goes on (`busy`).
export function lifeState(state, problem, busy = false) {
    if (state === 'plan limit' && problem?.until) return `${word('life', state)} · ${word('life', 'resets', { time: when(problem.until) })}`
    return state && Object.hasOwn(WORDS.life, state) ? word('life', state) : problem && !busy ? word('life', 'problem') : ''
}
// The state of a connection (`state`, `online` of /api/agent/channels); one that is connected and does not answer now is offline.
export const channelState = ({ state, online }) => word('channel', state === 'connected' && !online ? 'offline' : state)
// How much somebody who waits to come in has said.
export const messagesText = (count) => word('channel', count === 1 ? 'message' : 'messages', { count })
export function chatBarState({ paused, state = paused ? 'paused' : '', problem, stopping, busy, presence }) {
    const off = lifeState(state, problem, busy || stopping)
    const kind = stopping ? 'stopping' : busy ? 'busy' : !off && presence ? 'presence' : ''
    const activity = { stopping: tt('● 正在停止…', '● stopping…'), busy: `● ${word('step', 'working')}`, presence, '': '' }[kind]
    return { text: [off && (state === 'paused' ? '‖ ' : '● ') + off, activity].filter(Boolean).join(' · '), kind }
}
