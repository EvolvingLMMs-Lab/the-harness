// The behavior tree, the blackboard and the records of an agent in words, as /api/agent/behavior_tree,
// blackboard and memory give them. Nothing here computes a value: a number is only shortened.
import { tt, when } from './i18n.js'

const WHAT = {
    'signal received': '收到的信号', 'signal that arrived': '到达的信号', 'done in a wake that goes on': '进行中的唤醒做成的', 'strongest signal received': '最强的信号',
    'clock event': '时钟事件', clock: '时钟', 'time of day': '一天里的时刻', 'remaining quota': '剩余额度',
}
const EXTERNAL = 'external event '
const CLOCK = 'clock'

export function numberText(value) {
    if (typeof value !== 'number' || !Number.isFinite(value)) return String(value ?? '')
    return String(Number(value.toFixed(2)))
}

// What an item is of: a signal, an event, or a quantity of the world.
export function whatText(what) {
    const name = String(what || '')
    if (name.startsWith(EXTERNAL)) return `${tt('外部事件', 'External event')} ${name.slice(EXTERNAL.length)}`
    return WHAT[name] ? tt(WHAT[name], name[0].toUpperCase() + name.slice(1)) : name
}

export const valueText = (what, value) => (what === CLOCK && typeof value === 'number' ? when(value) : numberText(value))

// The item of a judgment: {name, about, cause}. `about` is the object it is about, or the one that contains it.
export function itemText(item) {
    if (item === 'cause') return { name: tt('触发原因', 'Cause of the tick'), about: '', cause: false }
    const about = item.object || (item.in ? `${item.in}/*` : '')
    return { name: whatText(item.what), about, cause: !!item.cause }
}

export const directionText = (direction) => (direction === 'not above' ? tt('不高于', 'not above') : tt('不低于', 'not below'))

export function thresholdText(threshold) {
    if (threshold && typeof threshold === 'object') return when(threshold.at)
    return numberText(threshold)
}

// A judgment in one line.
export function judgmentText({ item, direction, threshold }) {
    const { name, about, cause } = itemText(item)
    return [name, about, cause ? tt('（触发原因）', '(cause)') : '', directionText(direction), thresholdText(threshold)].filter(Boolean).join(' ')
}

const argumentText = (value) => (typeof value === 'string' ? value : JSON.stringify(value))

// A call in one line: the object, the program and what it is given.
export function callText(call) {
    if (!call || typeof call !== 'object') return String(call ?? '')
    if (call.own_tool) return [tt('自带工具', 'Own tool'), call.title, ...(call.paths || []).filter((path) => !String(call.title).includes(path))].join(' · ')
    const given = Object.entries(call.arguments || {}).map(([name, value]) => `${name}: ${argumentText(value)}`).join(', ')
    return `${call.path} ${call.program}${given ? `(${given})` : ''}`
}

// What a leaf does: {name, calls}. The calls of a wake are those before it.
export function actionText(action) {
    if (!action) return null
    if (action.kind === 'wake') return { name: tt('唤醒模型', 'Wake the model'), calls: (action.before || []).map(callText) }
    if (action.kind === 'call') return { name: tt('调用', 'Call'), calls: [callText(action)] }
    return { name: tt('无操作', 'Nothing'), calls: [] }
}

// The nodes as they are nested, from the list in walking order: the root, each with `name` and `nodes`.
export function nested(nodes) {
    const byPath = new Map((nodes || []).map((node) => [node.node, { ...node, name: String(node.node).split('/').pop(), nodes: [] }]))
    for (const node of byPath.values()) {
        node.nodes = (node.children || []).map((name) => byPath.get(`${node.node}/${name}`)).filter(Boolean)
    }
    return nodes && nodes.length ? byPath.get(nodes[0].node) : null
}

const ENDED = { stopped: ['已停止', 'Stopped'], failed: ['失败', 'Failed'], 'not begun': ['未开始', 'Not begun'], interrupted: ['中断', 'Interrupted'] }

// What a trigger led to: {state, tone, due, reason, calls: [{text, failed}]}. Null while it goes on.
export function resultText(result) {
    if (!result) return null
    const ended = ENDED[result.ended]
    const failure = result.returned === 'failure' || result.ended === 'failed'
    return {
        state: ended ? tt(ended[0], ended[1]) : failure ? tt('失败', 'Failed') : tt('完成', 'Done'),
        tone: failure ? 'failed' : ended ? 'off' : 'eff',
        due: typeof result.due !== 'boolean' ? '' : result.due ? tt('需要唤醒', 'Due') : tt('无需唤醒', 'Not due'),
        reason: String(result.reason || ''),
        calls: (result.calls || []).map((call) => ({ text: callText(call), failed: call && call.failed ? String(call.failed) : '' })),
    }
}

// What a record is of: the trigger of a node, or what the model recorded.
export function recordText(record) {
    const trigger = 'node' in record
    const cause = record.cause
    return {
        trigger,
        by: trigger ? record.node : tt('模型', 'Model'),
        text: trigger ? (cause ? [whatText(cause.what), cause.object, valueText(cause.what, cause.value)].filter((part) => part !== '' && part != null).join(' ') : '') : String(record.text ?? ''),
        result: trigger ? resultText(record.result) : null,
    }
}

// The records that are shown after the latest were read again: those that changed as they are now, and the new ones
// before them. When none of the latest is shown yet there may be others between, so only the latest stay.
export function withLatest(shown, latest) {
    if (!shown.length || !latest.some((one) => shown.some((old) => old.record === one.record))) return { records: latest, joined: false }
    const now = new Map(latest.map((one) => [one.record, one]))
    return { records: [...latest, ...shown.filter((old) => !now.has(old.record))], joined: true }
}

// Reads on until there is something, as a page can be empty although there is more.
export async function readRecords(read, before, wanted = () => true) {
    for (let at = before; ;) {
        const page = await read(at)
        if (!page || !wanted() || page.records.length || page.before == null) return page
        at = page.before
    }
}
