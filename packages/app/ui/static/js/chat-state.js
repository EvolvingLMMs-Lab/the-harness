import { tt } from './i18n.js'

// Why the agent takes nothing now or its model does not execute: `state` and `problem` of /api/agent/life and
// /api/agent/chat, in one name. Empty while it runs.
export function lifeState(state, problem) {
    return {
        paused: tt('身份已暂停', 'Identity paused'), 'no model': tt('未配置模型', 'No model'), 'model unusable': tt('模型不可用', 'Model unusable'),
        'out of quota': tt('额度已用完', 'Out of quota'), 'not open': tt('未运行', 'Not running'),
    }[state] || (problem ? tt('模型出错', 'Model error') : '')
}
export function chatBarState({ paused, state = paused ? 'paused' : '', problem, wait, stopping, busy, presence }) {
    const off = lifeState(state, problem)
    const kind = wait ? 'wait' : stopping ? 'stopping' : busy ? 'busy' : !off && presence ? 'presence' : ''
    const activity = { wait: tt('● 待批准', '● needs approval'), stopping: tt('● 正在停止…', '● stopping…'),
        busy: tt('● 运行中', '● running'), presence, '': '' }[kind]
    return { text: [off && (state === 'paused' ? '‖ ' : '● ') + off, activity].filter(Boolean).join(' · '), kind }
}
