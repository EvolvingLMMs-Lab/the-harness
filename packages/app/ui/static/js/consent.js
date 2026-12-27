// What an agent asks the person for, such as a command, something on a platform, or that something is installed, and who lets it do that without asking (/api/agent/consent). What the host gave is kept
// here for each identity, whichever page shows it, and all that is decided goes through `decide`, one kind of the host for each thing to press.
import { agent } from './api.js'
import { esc, tt, when } from './i18n.js'
import { icon } from './icons.js'
import { closeDialog, confirm, dialog, ic, menu, on, press, said, toast } from './ui.js'
import { commandRow } from './chat.js'
import { isWorkspace, nameOf } from './workspaces.js'
import { isOwn } from './branches.js'

export const TERMINAL = '/App/terminal', APP = '/App'
const EXECUTE = 'execute' // the program that executes a command
const ONCE = 'allow once', REFUSE = 'refuse', ALLOW = 'allow', CHOOSE = 'choose', WITHDRAW = 'withdraw', CONSENTING = 'consenting'
const NOTHING = { requests: [], answered: [], objects: [], held: [], not_entered: [] }

// ── what the host gave ──
const known = new Map(), counts = new Map(), stamps = new Map(), taken = new Map() // by identity
const opened = new Map() // by identity and request: a command whose output is shown, {} until that was read
const listeners = new Set()
let turn = 0

export function onChange(listener) { listeners.add(listener); return () => listeners.delete(listener) }
const tell = (id) => { for (const listener of [...listeners]) listener(id) }
export const of = (id) => known.get(id) || NOTHING

// An answer that was asked for before the one that is shown is older.
function take(id, asked, given) {
    if (asked < (taken.get(id) || 0)) return
    const before = known.get(id)
    taken.set(id, asked)
    known.set(id, { ...NOTHING, ...given })
    // what was decided while the agent was stopped and did not enter then: beside its request, and else once
    for (const one of before ? of(id).not_entered : []) {
        if (one.content.request == null && !before.not_entered.some((old) => old.time === one.time)) said({ error: reasonOf(one.reason) })
    }
    for (const one of of(id).answered) if (opened.has(`${id} ${keyOf(one)}`)) readOutput(id, one)
    tell(id)
}
export async function read(id) {
    const asked = ++turn, given = await agent.consent(id)
    if (given) take(id, asked, given)
    else if (!known.has(id)) stamps.delete(id) // it is asked again with the next pulse
}
export const want = (id) => { if (id && !taken.has(id)) { taken.set(id, 0); read(id) } }

// `consent` of the host's pulse, [stamp, how many requests nobody answered] by identity: what moved is read again, for those that are shown or wait.
export function pulse(now) {
    for (const [id, [stamp, count]] of Object.entries(now || {})) {
        if (stamps.get(id) === stamp) continue
        stamps.set(id, stamp)
        counts.set(id, count)
        if (count || taken.has(id)) read(id)
    }
}

export const keyOf = (one) => `${one.object}#${one.number}`
// What was answered to a request while the agent is stopped: {kind, content}, or nothing.
const heldFor = (id, one) => of(id).held.filter((h) => h.object === one.object && [ONCE, REFUSE, ALLOW, CHOOSE].includes(h.kind) && h.content.request === one.number).pop()
const failureOf = (id, one) => reasonOf(of(id).not_entered.filter((f) => f.object === one.object && f.content.request === one.number).pop()?.reason, '')
export const waiting = (id, object = null) => of(id).requests.filter((one) => (!object || one.object === object) && !heldFor(id, one))
export const count = (id) => (known.has(id) ? waiting(id).length : counts.get(id) || 0)

// Who may call a program of an object, "nobody", "agent" or "anyone", and what of that is decided and enters when the agent goes on.
export function rule(id, object, program = EXECUTE) {
    const one = of(id).objects.find((o) => o.object === object)
    if (!one?.programs?.[program]) return null
    const held = of(id).held.filter((h) => h.object === object && [ALLOW, WITHDRAW].includes(h.kind) && h.content.program === program).pop()
    return { who: one.programs[program], held: held?.kind, where: one.where, consenting: one.consenting }
}
// What a program is called for the person: of the things of a kind it is `<kind>/<name>`.
const SAID = { install: ['安装', 'Install'], disconnect: ['断开', 'Disconnect'], remove: ['移除', 'Remove'], send: ['发消息', 'Send messages'], begin: ['先找没说过话的人', 'Write to new people'], admit: ['放行来的人', 'Admit people'],
    read_request: ['看等着的人说了什么', 'Read what people who wait said'], read: ['读', 'Read'] }
export const programText = (program) => (SAID[program] ? tt(...SAID[program]) : String(program || '').replace(/_/g, ' ').replace('/', ' · '))
const isCommand = (one) => one.arguments?.command !== undefined
// The name of an object: what the host calls it, or else its path in the App.
export const objectText = (id, object) => (object === APP ? tt('应用', 'App') : of(id).objects.find((o) => o.object === object)?.title || String(object || '').replace(`${APP}/`, ''))

// ── deciding ──
// Why something did not enter, without the names of the programs that said so.
function reasonOf(text, otherwise = tt('没有成功', 'It did not succeed')) { return String(text || '').replace(/^.*?\w+Error: /s, '') || otherwise }
// Whether it entered, or will when the agent goes on; the reason why not is shown, or given to `failed`.
export async function decide(id, object, kind, content, failed = (r) => said(r)) {
    const asked = ++turn, r = await agent.decide(id, object, kind, content)
    if (!r.ok) { failed(r); return false }
    take(id, asked, r.data)
    if (r.data.entered) return true
    if (!r.data.waits) failed({ error: reasonOf(r.data.reason) })
    else toast(tt('恢复运行后生效', 'Takes effect on resume'))
    return !!r.data.waits
}

// The one sentence of what it costs, at the place where it is confirmed; none for what costs nothing that its name does not say.
function cost(one, always = false) {
    if (isCommand(one) || (one.program || EXECUTE) === EXECUTE) return costOf(one.where, always)
    if (one.program === 'install') return tt('装上的东西在这台电脑上运行，能做你在这台电脑上能做的任何事。', 'What is installed runs on this computer and can do anything you can do on it.')
    if (one.program === 'remove') return tt('里面的内容会一起没有，不能恢复。', 'Everything in it is gone, and that cannot be undone.')
    return ''
}
export function costOf(where, always = false) {
    if (where && !where.here) {
        return always ? tt(`命令在 ${where.machine} 上执行，能动你在那台机器上的账号能动的一切。`, `Commands run on ${where.machine} and can change anything your account there can change.`)
            : tt(`这条命令在 ${where.machine} 上执行，能动你在那台机器上的账号能动的一切。`, `This command runs on ${where.machine} and can change anything your account there can change.`)
    }
    return always ? tt('之后 Agent 在这里执行命令不再问你；命令能做你在这台电脑上能做的任何事。', 'The Agent will run commands here without asking you; they can do anything you can do on this computer.')
        : tt('同意之后，这条命令能做你在这台电脑上能做的任何事。', 'Once allowed, this command can do anything you can do on this computer.')
}
// `one`: what it is chosen for, {where, program, number}; a request with that number is allowed with it.
async function always(id, object, one) {
    const program = one.program || EXECUTE
    const yes = await confirm({ title: program === EXECUTE ? tt('以后都允许执行命令？', 'Always allow commands?') : tt(`以后都允许“${programText(program)}”？`, `Always allow “${programText(program)}”?`), text: cost({ ...one, arguments: {} }, true),
        yes: tt('以后都允许', 'Always allow'), danger: true })
    if (yes) await decide(id, object, ALLOW, { program, ...(one.number == null ? {} : { request: one.number }) })
}

// ── a request ──
// Nothing in a command is left unseen: what a page does not draw, or draws elsewhere, is written as its number.
export const exact = (text) => String(text ?? '').replace(/[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]/g,
    (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, '0')}`)

export function whereText(where) {
    if (!where) return ''
    if (where.machine) return `SSH · ${where.machine}${where.port ? `:${where.port}` : ''} · ${where.folder}`
    return where.folder || tt('工作目录', 'Work directory')
}
const placeText = (id, one) => (isCommand(one) ? whereText(one.where) : [objectText(id, one.object), one.of && String(one.of).replace(`${one.object}/`, '')].filter(Boolean).join(' · '))
// All that is requested: a command, or what a program is given.
const wholeText = (one) => (isCommand(one) ? [one.arguments.command, ...(one.options ? one.arguments.paths : [])]
    : Object.entries(one.arguments).map(([name, value]) => `${name}: ${typeof value === 'string' ? value : JSON.stringify(value)}`)).map(exact).join('\n')
const byText = (one, name) => (one.by?.path === '/Agent' ? name : one.by?.path || '')

function card(id, one, name) {
    const { seconds } = one.arguments, held = heldFor(id, one), open = rule(id, one.object, one.program), why = failureOf(id, one)
    // The model asks for a permission itself, for a tool of its own: the answers are the options that it gives.
    const asked = one.options, title = asked ? tt('请求许可', 'Permission request') : isCommand(one) ? tt('执行命令', 'Run command') : programText(one.program)
    const kept = held && { [ONCE]: tt('允许这一次', 'Allow once'), [REFUSE]: tt('拒绝', 'Refuse'), [ALLOW]: tt('以后都允许', 'Always allow'), [CHOOSE]: exact(asked?.find((o) => o.optionId === held.content.option)?.name) }[held.kind]
    const act = (kind, label, cls = '', arg = null) => `<button type="button"${cls} data-act="ask-${kind}"${arg == null ? '' : ` data-arg="${esc(arg)}"`}>${esc(label)}</button>`
    const place = [placeText(id, one), seconds && tt(`${seconds} 秒`, `${seconds} s`)].filter(Boolean).join(' · ')
    return `<div class="pe card ask" role="group" aria-label="${esc(title)}" ${attrs(id, one)}>`
        + `<div class="ah"><b>${icon(isCommand(one) ? 'terminal' : 'plugins')}<span>${esc(title)}</span></b><span class="ask-by">${esc([byText(one, name), when(one.time)].filter(Boolean).join(' · ')) }</span></div>`
        + (Object.keys(one.arguments).length ? `<pre tabindex="0">${esc(wholeText(one))}</pre>` : '')
        + `<p class="ask-where">${icon(one.where?.machine ? 'server' : isCommand(one) ? 'folder' : 'link', 13)}<span>${esc(place)}</span></p>`
        + (why && !held ? `<p class="c-failed">${esc(why)}</p>` : '')
        + (held ? `<p class="ask-held">${icon('clock', 13)}<span>${esc(kept)} · ${esc(tt('恢复运行后生效', 'Takes effect on resume'))}</span></p>`
            : asked ? `<div class="na">${asked.map((o) => act('choose', exact(o.name), o.kind === 'allow_once' ? ' class="pri"' : '', o.optionId)).join('')}</div>`
            : `${cost(one) ? `<p class="ask-cost">${esc(cost(one))}</p>` : ''}<div class="na">${act('once', tt('允许这一次', 'Allow once'), ' class="pri"')}`
                + (open?.who === 'nobody' && open.held !== ALLOW ? act('always', tt('以后都允许', 'Always allow')) : '') + `${act('refuse', tt('拒绝', 'Refuse'))}</div>`)
        + `</div>`
}
const attrs = (id, one) => `data-ask="${esc(keyOf(one))}" data-identity="${esc(id)}"`

// One that was answered is a row like that of a command: with what became of it.
function answered(id, one, name) {
    const shown = opened.get(`${id} ${keyOf(one)}`) || null
    const by = one.answered_by && participantText(one.answered_by)
    return commandRow({ state: one.state, reason: one.state === 'refused' ? failureOf(id, one) : '', ...one.command, command: isCommand(one) ? exact(one.arguments.command) : [programText(one.program), ...wholeText(one).split('\n')].filter(Boolean).join(' '), time: one.answered }, shown, {
        attrs: attrs(id, one), act: 'ask-toggle',
        name: { refused: tt('已拒绝', 'Refused'), unanswered: tt('没有人答', 'Nobody answered'), cancelled: tt('已取消', 'Cancelled') }[one.state] || tt('已允许', 'Allowed'),
        more: [[byText(one, name), by].filter(Boolean).join(' → '), placeText(id, one)].filter(Boolean).join(' · '),
    })
}

// The rows of an identity's requests, of one object or of all: {time, html, object, command: the number of what was executed}, those that wait at the end.
export function rows(id, name, object = null) {
    const { requests, answered: over } = of(id), here = (one) => !object || one.object === object
    return [...over.filter(here).map((one) => ({ time: one.answered, key: keyOf(one), html: answered(id, one, name), object: one.object, command: one.command?.number })),
        ...requests.filter(here).map((one) => ({ time: Infinity, key: keyOf(one), html: card(id, one, name), object: one.object }))]
}

async function readOutput(id, one) {
    const key = `${id} ${keyOf(one)}`, { number, state } = one.command || {}
    if (!number || state === 'started' || opened.get(key)?.output !== undefined) return
    let why = null
    const got = await agent.workspace(id, one.object, { number }, { onProblem: (p) => { why = p } })
    if (!opened.has(key)) return
    opened.set(key, got ? got.command : { problem: why?.error || tt('无法加载输出', 'Could not load output') })
    tell(id)
}

// Drawn anew, the row that had the keyboard has it still. Call it before, and what it gives after.
export function keepFocus(root) {
    const at = typeof document === 'undefined' ? null : document.activeElement, row = at?.closest?.('[data-ask]')
    if (!row || !root.contains?.(row)) return () => {}
    const { ask } = row.dataset, { act } = at.dataset
    return () => {
        if (root.contains(document.activeElement)) return
        const now = [...root.querySelectorAll('[data-ask]')].find((el) => el.dataset.ask === ask)
        const target = now?.querySelector(`[data-act="${act}"]`) || now?.querySelector('button, pre')
        target?.focus({ preventScroll: true })
    }
}

// ── who may, and who is asked ──
let app = null
const RULES = { nobody: ['要先同意', 'Ask first'], agent: ['以后都允许', 'Always allow'], anyone: ['所有对象都允许', 'Allowed for all objects'] }
const ruleText = (who) => tt(...RULES[who])

// The button beside the workspace under the composer, for the commands where the open window has them executed.
// `own`: the person says something in this conversation.
export const placeOf = (chat, own = chat === 'main') => (isWorkspace(chat) ? chat : own ? TERMINAL : null)
export function pickHtml(id, chat, own) {
    const found = rule(id, placeOf(chat, own))
    return found && `${icon('shield', 13)}<span>${esc(ruleText(found.who))}</span>${found.held ? icon('clock', 12) : ''}`
}
export function ruleItems(id, object, title) {
    const found = rule(id, object), later = tt('恢复运行后生效', 'Takes effect on resume')
    return !found ? [] : [
        { head: tt('执行命令', 'Run commands') },
        { label: ruleText('nobody'), checked: found.who === 'nobody', sub: found.held === WITHDRAW ? later : '',
            run: () => found.who !== 'nobody' || found.held === ALLOW ? decide(id, object, WITHDRAW, { program: EXECUTE }) : null },
        { label: ruleText('agent'), checked: found.who === 'agent', sub: found.held === ALLOW ? later : '',
            run: () => found.who === 'nobody' || found.held === WITHDRAW ? always(id, object, { where: found.where }) : null },
        ...(found.who === 'anyone' ? [{ label: ruleText('anyone'), checked: true }] : []),
        '-',
        { label: tt('谁能同意…', 'Who can approve…'), icon: 'users', run: () => people(id, object, title) },
    ]
}

// What an agent may do by one of its connections, a row for each program, each asked for first or not.
export function rulesDialog(id, object, title) {
    const one = of(id).objects.find((o) => o.object === object), programs = Object.keys(one?.programs || {})
    const d = dialog(`<h5>${esc(tt('Agent 能做什么', 'What the Agent may do'))} · ${esc(title)}</h5><div class="ra-members ask-rules">${programs.map((program) => {
        const open = rule(id, object, program), on = open.held ? open.held === ALLOW : open.who !== 'nobody'
        return `<div><span title="${esc(program)}">${esc(programText(program))}${open.held ? ` · ${esc(tt('恢复运行后生效', 'Takes effect on resume'))}` : ''}</span>${selectText(ruleText(on ? open.who === 'nobody' ? 'agent' : open.who : 'nobody'), program)}</div>`
    }).join('')}</div>`
        + `<div class="row"><span class="res" role="status"></span><button type="button" class="btn quiet" data-people>${esc(tt('谁能同意…', 'Who can approve…'))}</button><button type="button" class="btn" data-dismiss>${esc(tt('关闭', 'Close'))}</button></div>`)
    d.classList.add('ra-dialog')
    const res = d.querySelector('.res'), failed = (r) => { res.innerHTML = `<span class="c-failed">${esc(r.error)}</span>` }
    d.querySelector('[data-dismiss]').onclick = closeDialog
    d.querySelector('[data-people]').onclick = () => people(id, object, title)
    for (const button of d.querySelectorAll('[data-program]')) button.onclick = () => {
        const program = button.dataset.program, open = rule(id, object, program), on = open.held ? open.held === ALLOW : open.who !== 'nobody'
        const change = async (kind) => { if (await decide(id, object, kind, { program }, failed) && d.isConnected) rulesDialog(id, object, title) }
        menu(button, [{ label: ruleText('nobody'), checked: !on, run: () => on && change(WITHDRAW) }, { label: ruleText('agent'), checked: on, run: () => !on && change(ALLOW) }], { align: 'end', label: programText(program) })
    }
}
const selectText = (text, program) => `<button type="button" class="lb" data-program="${esc(program)}" aria-haspopup="menu">${esc(text)}${icon('down', 12)}</button>`

const ME = '@user'
const same = (a, b) => a.platform === b.platform && a.account === b.account
export function participantText({ platform, account }) {
    if (platform !== 'harness') return `${platform}:${account}`
    if (account === ME) return tt('你', 'You')
    return (app?.identities || []).find((one) => one.id === account)?.name || account
}
// Who is typed: a partner by its name or id, or somebody on a platform. Nothing if it is neither.
export function participantOf(text, identities = []) {
    const typed = text.trim(), named = identities.filter((one) => one.name === typed)
    const partner = identities.find((one) => one.id === typed) || (named.length === 1 && named[0])
    if (partner) return { platform: 'harness', account: partner.id }
    const [, platform, account] = typed.match(/^([^:\s]+):(\S.*)$/) || []
    return platform ? { platform, account } : null
}

function people(id, object, title) {
    const all = of(id).objects.find((o) => o.object === object)?.consenting || []
    const d = dialog(`<h5>${esc(tt('谁能同意', 'Who can approve'))} · ${esc(title)}</h5><div class="ra-members">${all.map((one, n) => {
        const name = participantText(one)
        return `<div><span title="${esc(`${one.platform}:${one.account}`)}">${esc(name)}</span>${ic('close', tt(`去掉 ${name}`, `Remove ${name}`), { attrs: `data-remove="${n}"` })}</div>`
    }).join('')}</div>`
        + `<form class="ask-add"><input class="field" placeholder="${esc(tt('名字，或 平台:账号', 'Name, or platform:account'))}" aria-label="${esc(tt('名字，或 平台:账号', 'Name, or platform:account'))}">`
        + `<button type="submit" class="btn quiet" data-default>${esc(tt('添加', 'Add'))}</button></form>`
        + `<div class="row"><span class="res" role="status"></span><button type="button" class="btn" data-dismiss>${esc(tt('关闭', 'Close'))}</button></div>`)
    d.classList.add('ra-dialog')
    const field = d.querySelector('input'), res = d.querySelector('.res')
    const failed = (r) => { res.innerHTML = `<span class="c-failed">${esc(r.error)}</span>` }
    const change = async (content) => {
        res.textContent = ''
        if (await decide(id, object, CONSENTING, content, failed) && d.isConnected) people(id, object, title)
    }
    d.querySelector('[data-dismiss]').onclick = closeDialog
    d.querySelector('form').onsubmit = (e) => {
        e.preventDefault()
        const one = participantOf(field.value, app?.identities)
        if (one) change({ add: [one] })
        else if (field.value.trim()) failed({ error: tt('没有这个名字；平台上的人写成 平台:账号', 'No such name; write people on a platform as platform:account') })
    }
    for (const button of d.querySelectorAll('[data-remove]')) press(button, async () => {
        const one = all[Number(button.dataset.remove)]
        // whoever takes themselves off cannot put themselves back
        if (all.length > 1 && same(one, { platform: 'harness', account: ME })) {
            const yes = await confirm({ title: tt('去掉你自己？', 'Remove yourself?'), yes: tt('去掉', 'Remove'), danger: true })
            if (yes) await decide(id, object, CONSENTING, { remove: [one] })
            return people(id, object, title)
        }
        await change({ remove: [one] })
    })
}

export function actions(theApp) {
    app = theApp
    const at = (node) => {
        const { ask, identity } = node.closest('[data-ask]').dataset
        return [identity, [...of(identity).requests, ...of(identity).answered].find((one) => keyOf(one) === ask)]
    }
    const answer = (kind) => (node) => { const [id, one] = at(node); return one && decide(id, one.object, kind, { request: one.number }) }
    on('ask-once', answer(ONCE))
    on('ask-refuse', answer(REFUSE))
    on('ask-choose', (node) => { const [id, one] = at(node); return one && decide(id, one.object, CHOOSE, { request: one.number, option: node.dataset.arg }) })
    on('ask-always', (node) => { const [id, one] = at(node); return one && always(id, one.object, one) })
    on('ask-toggle', (node) => {
        const [id, one] = at(node), key = `${id} ${keyOf(one)}`
        if (!opened.delete(key)) { opened.set(key, {}); readOutput(id, one) }
        tell(id)
    })
    on('consent-pick', (node) => {
        const object = placeOf(app.chat, isOwn(app)), title = object === TERMINAL ? tt('工作目录', 'Work directory') : app.workspaceName(object) || nameOf(object)
        menu(node, ruleItems(app.identity.id, object, title), { side: 'top', label: tt('执行命令', 'Run commands') })
    })
}
