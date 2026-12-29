// The behavior tree, the blackboard and the records of an agent in words, as /api/agent/behavior_tree,
// blackboard and memory give them. Nothing here computes a value: a number is only shortened.
// The names are those of words.js; the terminal chat and the command line say the same (src/harness/agent_text.py), which tests/frontend_cases.json holds.
import { when, word } from './i18n.js'
import { OWN_TOOLS, PROGRAMS, WORDS } from './words.js'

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

// What it did, step by step, as /api/agent/steps gives it.

const lastStep = (path) => String(path || '').replace(/\/+$/, '').split('/').pop()
const oneLine = (value) => String(value ?? '').split(/\s+/).filter(Boolean).join(' ')

// How long something took: whole seconds from ten on.
export function tookText(seconds) {
    const given = Math.max(Number(seconds) || 0, 0)
    if (given < 9.95) return word('took', 'seconds', { seconds: numberText(Math.floor(given * 10 + 0.5) / 10) })
    const whole = Math.floor(given + 0.5)
    if (whole < 60) return word('took', 'seconds', { seconds: whole })
    if (whole < 3600) return word('took', 'minutes', { minutes: Math.floor(whole / 60), seconds: whole % 60 })
    return word('took', 'hours', { hours: Math.floor(whole / 3600), minutes: Math.floor(whole % 3600 / 60) })
}

// Of which component of the App or the Agent an object is, by the names of PROGRAMS.
function componentOf(path) {
    const [top, component = ''] = String(path || '').replace(/^\/+|\/+$/g, '').split('/')
    if (top === 'App' && lastStep(path).startsWith('attachment-')) return 'attachments'
    if (top === 'App') return !component ? 'app' : Object.hasOwn(PROGRAMS, component) ? component : 'connected'
    if (top === 'Agent') return Object.hasOwn(PROGRAMS, component) ? component : 'agent'
    return 'file'
}

// What an argument names: a participant by the account, an object by the last step of its path.
function saidOf(value) {
    if (value && typeof value === 'object') {
        const account = String(value.account || lastStep(value.object))
        return account === '@user' ? word('participant', 'you') : account.replace(/^@+/, '')
    }
    const text = oneLine(value)
    return text.startsWith('/') ? lastStep(text) : text
}

const fieldsOf = (value) => (value && typeof value === 'object' && !Array.isArray(value) ? value : {})

function ownTool(step, names) {
    const [kind, verb] = OWN_TOOLS[Object.hasOwn(OWN_TOOLS, step.own_tool) ? step.own_tool : 'other']
    const given = fieldsOf(step.input)
    const named = kind === 'execute' ? given.command : ['search', 'web'].includes(kind) ? ['pattern', 'query', 'url'].map((name) => given[name]).find(Boolean) : null
    return { kind, verb, object: oneLine(Array.isArray(named) ? named.join(' ') : named) || names || oneLine(step.title) }
}

function calledProgram(step, names) {
    const programs = PROGRAMS[names ? 'file' : componentOf(step.path)], given = fieldsOf(step.arguments), program = String(step.program || '')
    const [kind, verb, about] = Object.hasOwn(programs, program) ? programs[program] : ['other', program || 'use', []]
    const name = about.map((one) => given[one]).find((one) => one != null && one !== '')
    const place = String(step.path || '').split('/').length > 3 ? lastStep(step.path) : ''
    return { kind, verb, object: kind === 'execute' && name ? oneLine(name) : names || (name != null ? saidOf(name) : place) }
}

// One step in words: {kind, verb, object, outcome, failed}.
export function stepText(step) {
    const files = step.files || [], names = files.map((one) => one.name).join(', ')
    const { kind, verb, object } = 'own_tool' in step ? ownTool(step, names) : calledProgram(step, names)
    const changes = [...new Set(files.map((one) => one.change || ''))]
    const became = kind === 'edit' && verb === 'edit' && changes.length === 1 ? { created: 'create', removed: 'delete' }[changes[0]] : null
    const { state, exit_code: code, lines } = step, failed = state === 'failed', ended = code == null ? '' : word('command', 'ended', { code })
    const outcome = []
    if (failed) outcome.push(ended, oneLine(step.reason) || (ended ? '' : word('command', 'failed')))
    else if (state === 'waiting') outcome.push(word('step', 'waiting'))
    else if (state === 'done') outcome.push(lines && ['read', 'search', 'execute', 'web'].includes(kind) ? word('step', lines === 1 ? 'line' : 'lines', { count: lines }) : ended)
    else if (state !== 'in progress') outcome.push(word('answered', state))
    return { kind, verb: word('step', became || verb), object, outcome: outcome.filter(Boolean).join(' · '), failed }
}

// The words that a step sent or wrote down. Not for a file: that is opened.
export function stepWords(step) {
    const given = (step.files || []).length ? {} : fieldsOf(step.arguments)
    const said = ['content', 'body', 'text'].map((name) => given[name]).find(Boolean)
    if (said && typeof said === 'object') return said.text || (said.blocks || []).map((one) => (one && (one.text || one.name)) || '').join('\n')
    return typeof said === 'string' ? said : ''
}

// The steps of a work without what it said in the conversation, which is shown as a message.
export const stepsDone = (work) => (work.steps || []).filter((one) => !('said' in one))

// How many steps of each kind there were, and how many that were asked for and not allowed, or not yet.
export function countsText(work) {
    const counts = {}
    for (const step of stepsDone(work)) {
        const kind = ['waiting', 'refused', 'unanswered', 'cancelled'].includes(step.state) ? 'not done' : stepText(step).kind
        counts[kind] = (counts[kind] || 0) + 1
    }
    if (work.not_recorded) counts['not recorded'] = work.not_recorded
    return Object.keys(WORDS.steps).filter((kind) => counts[kind]).map((kind) => word('steps', kind, { count: counts[kind] })).join(' · ')
}

// A work in one line, {text, state, reason}: how long it took, how it ended if not as it should, and what it did.
export function workText(work) {
    const took = work.ended == null ? '' : word('took', 'took', { time: tookText(work.ended - work.time) })
    return { text: [took, countsText(work)].filter(Boolean).join(' · '), state: work.state === 'done' ? '' : word('result', work.state), reason: String(work.reason || '') }
}
