import { tt, when } from './i18n.js'

// Why the agent takes nothing now or its model does not execute: `state` and `problem` of /api/agent/life and
// /api/agent/chat, in one name. Empty while it runs.
export function lifeState(state, problem) {
    return {
        paused: tt('身份已暂停', 'Identity paused'), 'no model': tt('未配置模型', 'No model'),
        'out of quota': tt('额度已用完', 'Out of quota'), 'not open': tt('未运行', 'Not running'),
        'plan limit': [tt('已到套餐上限', 'Plan limit reached'), problem?.until && tt(`${when(problem.until)} 重置`, `resets ${when(problem.until)}`)].filter(Boolean).join(' · '),
    }[state] || (problem ? tt('模型出错', 'Model error') : '')
}
export function chatBarState({ paused, state = paused ? 'paused' : '', problem, stopping, busy, presence }) {
    const off = lifeState(state, problem)
    const kind = stopping ? 'stopping' : busy ? 'busy' : !off && presence ? 'presence' : ''
    const activity = { stopping: tt('● 正在停止…', '● stopping…'), busy: tt('● 运行中', '● running'), presence, '': '' }[kind]
    return { text: [off && (state === 'paused' ? '‖ ' : '● ') + off, activity].filter(Boolean).join(' · '), kind }
}
