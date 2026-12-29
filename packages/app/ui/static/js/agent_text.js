// The behavior tree, the blackboard and the records of an agent in words, as /api/agent/behavior_tree,
// blackboard and memory give them. Nothing here computes a value: a number is only shortened.
// The names are those of words.js; the terminal chat and the command line say the same (src/harness/agent_text.py), which tests/frontend_cases.json holds.
import { tt, when, word } from './i18n.js'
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
    if (!name.startsWith(EXTERNAL)) return word('item', name)
    const event = name.slice(EXTERNAL.length)
    return Object.hasOwn(WORDS.event, event) ? word('event', event) : `${word('tree', 'external event')} ${event}`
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

const placeText = (item) => item.object || (item.in ? `${item.in.replace(/\/$/, '')}/*` : item.no_object ? word('tree', 'no object') : '')

// What a judgment is about: each kind of item with its objects, `<path>/*` for whatever that one contains.
export function itemsText(item) {
    if (item === 'cause') return [{ name: word('tree', 'cause'), about: [] }]
    const kinds = new Map()
    for (const one of item.any || [item]) {
        const name = whatText(one.what), about = placeText(one)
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

const listed = (names) => [...new Set(names)].join(tt('、', ', '))

// An object as a person calls it: what the Agent or the App contains by its name there, with what follows in the path.
export function objectText(path) {
    const steps = String(path || '').split('/').filter((step) => step && step !== '*')
    if (steps.length > 1 && (steps[0] === 'App' || steps[0] === 'Agent')) steps.shift()
    return [word('object', steps[0]), ...steps.slice(1)].join('/')
}

// What a value is, without the signs that it is written with.
function plainValue(value, name = '') {
    if (name === 'time' && typeof value === 'number') return when(value)
    if (typeof value === 'string' && /^\/(App|Agent)\/\S+$/.test(value)) return objectText(value)
    if (Array.isArray(value)) return value.map((one) => plainValue(one)).join(tt('；', '; '))
    if (value?.account) return value.account // a participant
    if (value && typeof value === 'object') return Object.entries(value).map(([key, one]) => `${word('given', key)} ${plainValue(one, key)}`).join(tt('，', ', '))
    return numberText(value)
}

// What a trigger is called: what came, or that nothing did but the clock went on. A message of a platform has the name of a message, and an event that has none
// is a change of the object that it is of.
export const triggerName = (cause) => listed((!cause ? [] : cause.each || [cause]).map(({ what }) => {
    const [object, kind] = String(what || '').startsWith(EXTERNAL) ? what.slice(EXTERNAL.length).split('/') : []
    if (!object || Object.hasOwn(WORDS.event, `${object}/${kind}`)) return whatText(what)
    return kind === 'message' ? word('event', 'chat/message') : word('event', 'other', { object: word('object', object) })
})) || word('item', 'clock event')

// What was done in it, in the words for the calls of a node, each once. What an external agent did by its own tools has the one name for them, and where the model
// went before it did something is not said.
export const doneText = (calls) => listed((calls || []).map((call) => {
    if (!call || typeof call !== 'object' || call.program === 'move') return ''
    return call.own_tool ? word('tree', 'own tool') : call.path ? callsText({ kind: 'call', ...call })[0].name : ''
}).filter(Boolean))

// The calls of an action, each {name, path: of an object inside the one that the name says, else '', given: [{name, value}]}.
export function callsText(action) {
    const calls = action?.kind === 'wake' ? action.before || [] : action?.kind !== 'call' ? [] : action.program === 'call_in_order' ? action.arguments?.calls || [] : [action]
    return calls.map(({ path, program, arguments: given }) => {
        const [, within, object, ...inside] = String(path || '').split('/'), own = within === 'Agent' && !object
        const step = own ? program : `${object}/${program}`, known = Object.hasOwn(WORDS.step, step)
        return {
            name: known ? word('step', step) : own ? program : `${objectText(path)} ${program}`,
            path: known && inside.length ? path : '',
            given: typeof given === 'string' ? [{ name: '', value: given }] : Object.entries(given || {}).map(([name, value]) => ({ name: word('given', name), value: plainValue(value, name) })),
        }
    })
}

// What a condition is about, in a few words: the hours, or else the objects or events of its first judgment. '' if it holds for whatever came.
function aboutText(condition) {
    const judgments = condition.filter(({ item }) => item !== 'cause'), [first] = judgments
    if (!first) return ''
    if (first.item.what === TIME_OF_DAY) {
        const hour = (direction) => judgments.filter((one) => one.item.what === TIME_OF_DAY && one.direction === direction).map(thresholdText)[0] || ''
        const from = hour('not below'), to = hour('not above')
        return from && to ? `${from} – ${to}` : from ? tt(`${from} 起`, `From ${from}`) : tt(`${to} 前`, `Until ${to}`)
    }
    const things = (first.item.any || [first.item]).map(({ what, object, in: container }) => (what.startsWith(EXTERNAL) || !(object || container) ? whatText(what) : objectText(object || container)))
    return listed(things)
}

// What a node is called where there is room for a few words: a call by what it does, any other by what it is for, or else by what it is.
export function nodeName({ kind, condition = [], action }, depth = 1) {
    if (!depth) return word('tree', 'root')
    return (action?.kind === 'call' && listed(callsText(action).map(({ name }) => name))) || aboutText(condition) || word('tree', action ? action.kind : kind)
}

// The nodes as they are nested, from the list in walking order: the root, each with `nodes`.
export function nested(nodes) {
    const byPath = new Map((nodes || []).map((node) => [node.node, { ...node, nodes: [] }]))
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
export function withLatest(shown, latest, key = 'record') {
    if (!shown.length || !latest.some((one) => shown.some((old) => old[key] === one[key]))) return { records: latest, joined: false }
    const now = new Set(latest.map((one) => one[key]))
    return { records: [...latest, ...shown.filter((old) => !now.has(old[key]))], joined: true }
}

// Reads on until there is something, as a page can be empty although there is more.
export async function readRecords(read, before, wanted = () => true) {
    for (let at = before; ;) {
        const page = await read(at)
        if (!page || !wanted() || page.records.length || page.before == null) return page
        at = page.before
    }
}
