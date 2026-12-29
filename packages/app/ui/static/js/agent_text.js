// The behavior tree, the blackboard and the records of an agent in words, as /api/agent/behavior_tree,
// blackboard and memory give them. Nothing here computes a value: a number is only shortened.
// The names are those of words.js; the terminal chat and the command line say the same (src/harness/agent_text.py), which tests/frontend_cases.json holds.
import { when, word } from './i18n.js'
import { WORDS } from './words.js'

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
    return name.startsWith(EXTERNAL) ? `${word('tree', 'external event')} ${name.slice(EXTERNAL.length)}` : word('item', name)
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

const aboutText = (item) => item.object || (item.in ? `${item.in.replace(/\/$/, '')}/*` : item.no_object ? word('tree', 'no object') : '')

// What a judgment is about: each kind of item with its objects, `<path>/*` for whatever that one contains.
export function itemsText(item) {
    if (item === 'cause') return [{ name: word('tree', 'cause'), about: [] }]
    const kinds = new Map()
    for (const one of item.any || [item]) {
        const name = whatText(one.what), about = aboutText(one)
        if (!kinds.has(name)) kinds.set(name, [])
        if (about) kinds.get(name).push(about)
    }
    return [...kinds].map(([name, about]) => ({ name, about }))
}

export const directionText = (direction) => word('tree', direction)

export function thresholdText({ item, threshold }) {
    if (threshold && typeof threshold === 'object') return when(threshold.at)
    return valueText(item.what, threshold)
}

// A judgment in one line.
export function judgmentText(judgment) {
    const items = itemsText(judgment.item).map(({ name, about }) => [name, about.join(', ')].filter(Boolean).join(' ')).join(` ${word('tree', 'or')} `)
    return [items, directionText(judgment.direction), thresholdText(judgment)].join(' ')
}

const argumentText = (value) => (typeof value === 'string' ? value : JSON.stringify(value))

// A call in one line: the object, the program and what it is given.
export function callText(call) {
    if (!call || typeof call !== 'object') return String(call ?? '')
    if (call.own_tool) {
        const title = String(call.title ?? ''), command = call.input && call.input.command
        const more = [Array.isArray(command) ? command.join(' ') : command, ...(call.paths || [])].filter((one) => typeof one === 'string' && one && !title.includes(one))
        return [word('tree', 'own tool'), title || call.own_tool, ...more].join(' · ')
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
    if (action.kind === 'wake') return { name: word('tree', 'wake'), calls: (action.before || []).map(callText) }
    if (action.kind === 'call') return { name: word('tree', 'call'), calls: [callText(action)] }
    return { name: word('tree', 'nothing'), calls: [] }
}

// The calls of an action, each {name, given: its arguments in a line, path: of the object, where that is not the agent itself}.
export function callsText(action) {
    const calls = !action ? [] : action.kind === 'wake' ? action.before || [] : action.kind !== 'call' ? [] : Array.isArray(action.arguments?.calls) ? action.arguments.calls : [action]
    return calls.map(({ path, program, arguments: given }) => ({
        name: word('step', program), path: path === '/Agent' ? '' : String(path ?? ''),
        given: !given || typeof given === 'string' ? given || '' : Object.entries(given).map(([name, value]) => `${name}: ${argumentText(value)}`).join(', '),
    }))
}

// What a node is called where there is room for a few words: a call by its program, else by what it is for, else by what it is.
export function nodeName({ kind, condition = [], action }, depth = 1) {
    if (!depth) return word('tree', 'root')
    if (action?.kind === 'call') {
        const object = String(action.path || '').split('/').pop(), program = word('step', action.program)
        return WORDS.step[action.program] || !object || object === 'Agent' ? program : `${object} ${program}`
    }
    if (condition.length) return itemsText(condition[0].item)[0].name
    return word('tree', action ? action.kind : kind)
}

// The nodes as they are nested, from the list in walking order: the root, each with `name` and `nodes`.
export function nested(nodes) {
    const byPath = new Map((nodes || []).map((node) => [node.node, { ...node, name: String(node.node).split('/').pop(), nodes: [] }]))
    for (const node of byPath.values()) {
        node.nodes = (node.children || []).map((name) => byPath.get(`${node.node}/${name}`)).filter(Boolean)
    }
    return nodes && nodes.length ? byPath.get(nodes[0].node) : null
}

// How often the tree was rewritten; '' if it never was.
export const rewritesText = (count) => (count ? word('tree', count === 1 ? 'rewrite' : 'rewrites', { count }) : '')

// What a trigger led to: {state, tone, due, reason, calls: [{text, output, failed}]}. Null while it goes on.
export function resultText(result) {
    if (!result) return null
    const ended = result.ended !== 'done' && Object.hasOwn(WORDS.result, result.ended ?? '')
    const failure = result.returned === 'failure' || result.ended === 'failed'
    return {
        state: word('result', ended ? result.ended : failure ? 'failed' : 'done'),
        tone: failure ? 'failed' : ended ? 'off' : 'eff',
        due: typeof result.due !== 'boolean' ? '' : word('result', result.due ? 'due' : 'not due'),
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
        by: trigger ? record.node : word('result', 'model'),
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
