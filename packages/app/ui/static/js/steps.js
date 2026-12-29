// What the agent did for a conversation, step by step (/api/agent/steps): in the transcript a row for each time it did something, closed once that is over, with
// a row for each step when it is opened, and for a step what came of it. What it says there is a message and no step.
import { isShown, stepText, stepWords, stepsDone, tookText, usedText, workText } from './agent_text.js'
import { esc, tt, when, word } from './i18n.js'
import { icon } from './icons.js'

export const IN_PROGRESS = 'in progress'
const SHOWN = 100 // steps of a work that are drawn at first, the last ones
const FOLDED = 12 // lines of what a step gave that are seen at first
const GLYPH = { read: 'file', search: 'search', edit: 'edit', execute: 'terminal', web: 'link', browser: 'browser', memory: 'context', chat: 'chat', calendar: 'calendar', tasks: 'check',
    moments: 'image', showcase: 'star', app: 'plugins', behavior_tree: 'branch', other: 'command' }

const isOver = (work) => work.state !== IN_PROGRESS
const waits = (step) => step.state === IN_PROGRESS || step.state === 'waiting'
// Whether nothing can become of it any more.
export const settled = (work) => isOver(work) && !work.steps.some(waits)

const recordOf = (step) => Number(step.step.split('.')[0])

// What to ask for so that the works that are held are as they are now: those to which something was added since, and of the first that is not over only the steps from the first on that can change.
export function toAsk(works) {
    const next = Math.max(0, ...works.flatMap((one) => [one.work, one.steps.length ? recordOf(one.steps[one.steps.length - 1]) : 0])) + 1
    const first = works.find((one) => !settled(one))
    if (!first) return { record: next }
    const changes = first.steps.findIndex(waits), after = first.steps[(changes < 0 ? first.steps.length : changes) - 1]
    return { record: first.work, ...(after ? { work: first.work, after: after.step } : {}) }
}

// The works that are held with those that were given for `asked`. One that is not given although it was asked for is no more.
export function withGiven(works, given, { record = Infinity } = {}) {
    const held = new Map(works.map((one) => [one.work, one]))
    for (const work of held.keys()) if (work >= record) held.delete(work)
    for (const { after, ...one } of given) {
        const before = after ? works.find((work) => work.work === one.work)?.steps || [] : []
        held.set(one.work, { ...one, steps: [...before.slice(0, before.findIndex((step) => step.step === after) + 1), ...one.steps] })
    }
    return [...held.values()].sort((a, b) => a.work - b.work)
}

// ── drawing ──
// `opened`, a Map of a conversation: by "work <number>" whether the person opened or closed it, by "all <number>" whether all its steps are drawn,
// by "step <name>" null or all that is known of the step ({} until it is read, or its `problem`), by "whole <name>" whether all of what it gave is seen.
const isOpen = (work, opened) => opened.get(`work ${work.work}`) ?? !isOver(work)
const timer = (since) => (since ? `<span class="tk" data-since="${since}"></span>` : '')
const spinning = '<span class="spin"></span>'

function resultHtml(step, known, opened) {
    if (known.problem) return `<p class="c-failed">${esc(known.problem)}</p>`
    if (!known.record) return `<p>${spinning}</p>`
    const { kind, failed } = stepText(step), files = step.why === 'no file' ? [] : step.files || []
    const text = [stepWords(known), kind === 'edit' ? '' : known.output || ''].filter(Boolean).join('\n\n').replace(/\s+$/, '')
    const lines = text ? text.split('\n') : [], whole = opened.get(`whole ${step.step}`) || lines.length <= FOLDED
    const shown = whole ? lines : kind === 'execute' ? lines.slice(-FOLDED) : lines.slice(0, FOLDED) // what a command came to is at its end
    const took = known.seconds >= 0.05 ? tookText(known.seconds) : '', code = known.exit_code == null ? '' : word('command', 'ended', { code: known.exit_code })
    const about = [known.time ? when(known.time) : '', took, failed ? '' : code].filter(Boolean).join(' · ')
    return files.map((file) => `<button type="button" class="did-file" data-act="open-file" data-path="${esc(file.path)}" title="${esc(file.path)}">${icon('file', 13)}<span>${esc(file.name)}</span>`
        + `${file.change ? `<small>${esc(word('step', { created: 'create', changed: 'edit', removed: 'delete' }[file.change]))}</small>` : ''}</button>`).join('')
        + (failed && known.reason && !known.why && !text.includes(known.reason) ? `<p class="c-failed">${esc(known.reason)}</p>` : '')
        + (text ? `<pre tabindex="0">${esc(shown.join('\n'))}</pre>` : kind === 'execute' && !waits(known) ? `<p>${tt('无输出', 'No output')}</p>` : '')
        + (known.left_out ? `<p>${esc(word('step', 'left out', { count: known.left_out }))}</p>` : '')
        + `<div class="did-foot"><span>${esc(about)}</span>`
        + (lines.length > FOLDED ? `<button type="button" data-act="step-whole" data-arg="${esc(step.step)}" aria-expanded="${whole}">${whole ? tt('收起', 'Show less') : esc(tt(`全部 ${lines.length} 行`, `All ${lines.length} lines`))}</button>` : '')
        + `<button type="button" data-act="step-copy" data-arg="${esc(step.step)}">${icon('copy', 12)}${esc(word('step', 'copy'))}</button></div>`
}

function stepHtml(step, opened) {
    const { kind, verb, object, outcome, failed } = stepText(step), known = opened.get(`step ${step.step}`), id = esc(step.step)
    const command = kind === 'execute' && known && (step.arguments?.command || step.input?.command), about = typeof command === 'string' ? command : object
    return `<div class="did${known ? ' open' : ''}${failed ? ' failed' : ''}" data-step="${id}">`
        + `<button type="button" data-act="step-toggle" data-arg="${id}" aria-expanded="${!!known}" title="${esc([verb, object].filter(Boolean).join(' '))}">`
        + `<span class="did-i">${step.state === IN_PROGRESS ? spinning : icon(failed ? 'alert' : GLYPH[kind], 13)}</span><span class="did-v">${esc(verb)}</span>`
        + `${about ? `<code>${esc(about)}</code>` : ''}<span class="did-o">${esc(outcome)}</span>${step.state === IN_PROGRESS ? timer(step.time) : ''}</button>`
        + `${known ? `<div class="did-more">${resultHtml(step, known, opened)}</div>` : ''}</div>`
}

// What a wake that goes on is at: a step, or that it works.
export function nowText(live, stopping = false) {
    const step = live?.step && stepText(live.step)
    return stopping ? tt('正在停止…', 'Stopping…') : step ? [step.verb, step.object].filter(Boolean).join(' ') : word('step', 'working')
}
// The row that turns while a wake goes on: that, and since when.
export function nowHtml(live, stopping = false, cls = 'pe think') {
    return `<div class="${cls}${stopping ? ' stopping' : ''}" data-now role="status">${spinning}<span class="t">${esc(nowText(live, stopping))}</span>${stopping ? '' : timer(Number(live?.step ? live.step.time : live?.since) || 0)}</div>`
}

// What the model used for a work, under its steps.
function usedHtml(work) {
    const said = usedText(work.used)
    return said.length ? `<dl class="work-used" data-step="used">${said.map(({ name, value }) => `<div><dt>${esc(name)}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl>` : ''
}

// One work. `live` is what goes on for the conversation; with `last` the last row of this work says what that does. With `told` a card below says why it
// failed: what its model said is seen once it is opened.
export function workHtml(work, opened = new Map(), { live = null, stopping = false, last = false, told = false } = {}) {
    const open = isOpen(work, opened), { text, state, reason } = workText(work), bad = work.state === 'failed'
    const steps = stepsDone(work).filter((one) => !(live?.step && one.step === live.step.step))
    const from = !open || opened.get(`all ${work.work}`) ? 0 : Math.max(0, steps.length - SHOWN)
    return `<div class="pe work${open ? ' open' : ''}${bad ? ' failed' : ''}" data-work="${work.work}">`
        + `<button type="button" class="work-head" data-act="work-toggle" data-arg="${work.work}" aria-expanded="${open}">${icon('right', 12)}`
        + `${state ? `<b>${esc(state)}</b>` : ''}<span>${esc(text)}</span>${reason && !told ? `<small title="${esc(reason)}">${esc(reason)}</small>` : ''}</button>`
        + (!open ? '' : `<div class="work-steps">${from ? `<button type="button" class="did-earlier" data-act="work-all" data-arg="${work.work}" data-step="earlier">${esc(word('step', 'earlier', { count: from }))}</button>` : ''}`
            + `${steps.slice(from).map((one) => stepHtml(one, opened)).join('')}${last ? nowHtml(live, stopping, 'did think') : ''}${reason && told ? `<p class="c-failed">${esc(reason)}</p>` : ''}${usedHtml(work)}</div>`)
        + `</div>`
}

// The rows of the works, {time, ended, work, open, html(given)}; those of which there is nothing to say have none.
export const rows = (works, opened) => works.filter(isShown).map((work) => ({ time: work.time, ended: work.ended, work: work.work, open: isOpen(work, opened), html: (now) => workHtml(work, opened, now) }))

// The requests that a step of these was, "<object>#<number>": these are not shown once more beside it.
export const requested = (works) => new Set(works.flatMap((work) => work.steps.map((one) => one.asked)).filter(Boolean))

// ── drawing anew ──
// A row changes in place: what is the same stays, with the reading position in it and the keyboard on it, and what turns goes on turning.
const same = (now, next) => now.isEqualNode(next)
function patchTurning(now, next) {
    now.className = next.className
    const [a, b] = [now, next].map((el) => el.querySelector('.t'))
    if (a.textContent !== b.textContent) a.textContent = b.textContent
    const [c, d] = [now, next].map((el) => el.querySelector('[data-since]'))
    if (c && d) c.setAttribute('data-since', d.getAttribute('data-since'))
    else if (d) now.append(d)
    else c?.remove()
}
const isTurning = (el) => el.hasAttribute('data-now')

export function patchRow(now, next) {
    if (isTurning(now) && isTurning(next)) {
        patchTurning(now, next)
        now.classList.add('still')
        return true
    }
    if (!now.dataset.work || now.dataset.work !== next.dataset.work) return false
    now.className = `${next.className} still`
    const [head, headNext] = [now, next].map((el) => el.querySelector('.work-head'))
    if (!same(head, headNext)) {
        head.innerHTML = headNext.innerHTML
        head.setAttribute('aria-expanded', headNext.getAttribute('aria-expanded'))
    }
    const [list, listNext] = [now, next].map((el) => el.querySelector('.work-steps'))
    if (!list || !listNext) {
        list?.remove()
        if (listNext) now.append(listNext)
        return true
    }
    const key = (el) => (isTurning(el) ? 'now' : el.dataset.step), held = new Map([...list.children].map((el) => [key(el), el]))
    let at = list.firstElementChild
    for (const el of [...listNext.children]) {
        const old = held.get(key(el))
        held.delete(key(el))
        if (old && isTurning(el)) patchTurning(old, el)
        const keep = old && (isTurning(el) || same(old, el)) ? old : el
        if (keep === at) at = at.nextElementSibling
        else {
            if (old && keep !== old) { if (old === at) at = at.nextElementSibling; old.remove() }
            list.insertBefore(keep, at)
        }
    }
    for (const el of held.values()) el.remove()
    return true
}
