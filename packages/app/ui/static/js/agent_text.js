// The behavior tree, the blackboard and the records of an agent in words, as /api/agent/behavior_tree,
// blackboard and memory give them. Nothing here computes a value: a number is only shortened.
import { tt, when } from './i18n.js'

const WHAT = {
    'signal received': '收到的信号', 'signal that arrived': '到达的信号', 'done in a wake that goes on': '进行中的唤醒做成的', 'strongest signal received': '最强的信号',
    'clock event': '时钟事件', clock: '时钟', 'time of day': '一天里的时刻', 'remaining quota': '剩余额度',
}
const EXTERNAL = 'external event '
const CLOCK = 'clock'
const TIME_OF_DAY = 'time of day'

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

// Hours since midnight as a clock shows them.
function hoursText(hours) {
    const minutes = Math.floor(hours * 60 + 1e-3)
    return [Math.floor(minutes / 60), minutes % 60].map((part) => String(part).padStart(2, '0')).join(':')
}

export function valueText(what, value) {
    if (typeof value !== 'number') return numberText(value)
    return what === CLOCK ? when(value) : what === TIME_OF_DAY ? hoursText(value) : numberText(value)
}

const aboutText = (item) => item.object || (item.in ? `${item.in.replace(/\/$/, '')}/*` : item.no_object ? tt('无对象', 'no object') : '')

// What a judgment is about: each kind of item with its objects, `<path>/*` for whatever that one contains.
export function itemsText(item) {
    if (item === 'cause') return [{ name: tt('任何到达项', 'Whatever arrived'), about: [] }]
    const kinds = new Map()
    for (const one of item.any || [item]) {
        const name = whatText(one.what), about = aboutText(one)
        if (!kinds.has(name)) kinds.set(name, [])
        if (about) kinds.get(name).push(about)
    }
    return [...kinds].map(([name, about]) => ({ name, about }))
}

export const directionText = (direction) => (direction === 'not above' ? tt('不高于', 'not above') : tt('不低于', 'not below'))

export function thresholdText({ item, threshold }) {
    if (threshold && typeof threshold === 'object') return when(threshold.at)
    return valueText(item.what, threshold)
}

// A judgment in one line.
export function judgmentText(judgment) {
    const items = itemsText(judgment.item).map(({ name, about }) => [name, about.join(', ')].filter(Boolean).join(' ')).join(tt(' 或 ', ' or '))
    return [items, directionText(judgment.direction), thresholdText(judgment)].join(' ')
}

const argumentText = (value) => (typeof value === 'string' ? value : JSON.stringify(value))

// A call in one line: the object, the program and what it is given.
export function callText(call) {
    if (!call || typeof call !== 'object') return String(call ?? '')
    if (call.own_tool) {
        const title = String(call.title ?? ''), command = call.input && call.input.command
        const more = [Array.isArray(command) ? command.join(' ') : command, ...(call.paths || [])].filter((one) => typeof one === 'string' && one && !title.includes(one))
        return [tt('自带工具', 'Own tool'), title || call.own_tool, ...more].join(' · ')
    }
    const given = typeof call.arguments === 'string' ? call.arguments
        : Object.entries(call.arguments || {}).map(([name, value]) => `${name}: ${argumentText(value)}`).join(', ')
    const program = [call.path, call.program].filter(Boolean).join(' ')
    return program && given ? `${program}(${given})` : program || given // what names no program was written so by the model
}

const plainText = (value) => (value == null ? '' : argumentText(value)).trim()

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

// What a trigger led to: {state, tone, due, reason, calls: [{text, output, failed}]}. Null while it goes on.
export function resultText(result) {
    if (!result) return null
    const ended = ENDED[result.ended]
    const failure = result.returned === 'failure' || result.ended === 'failed'
    return {
        state: ended ? tt(ended[0], ended[1]) : failure ? tt('失败', 'Failed') : tt('完成', 'Done'),
        tone: failure ? 'failed' : ended ? 'off' : 'eff',
        due: typeof result.due !== 'boolean' ? '' : result.due ? tt('需要唤醒', 'Due') : tt('无需唤醒', 'Not due'),
        reason: String(result.reason || ''),
        calls: (result.calls || []).map((call) => ({
            text: callText(call),
            output: call && call.own_tool ? plainText(call.result) : '',
            failed: call && call.failed ? argumentText(call.failed) : '',
        })),
    }
}

// What a record is of: the trigger of a node, with what `came`, or what the model recorded.
export function recordText(record) {
    const trigger = 'node' in record, cause = record.cause
    return {
        trigger,
        by: trigger ? record.node : tt('模型', 'Model'),
        text: trigger ? '' : String(record.text ?? ''),
        came: !trigger || !cause ? [] : (cause.each || [cause]).map((one) => ({ name: whatText(one.what), object: one.object || '', value: valueText(one.what, one.value) })),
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
