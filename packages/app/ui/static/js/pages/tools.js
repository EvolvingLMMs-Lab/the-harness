// Customize › Tools & Permissions: whether the partner asks before it executes commands and who can answer, the web, its workspaces, and
// the MCP servers and channels it is connected to. Each is the same setting as at the other places that show it: what is asked first is
// kept in consent.js, which the button under the composer reads too.
import { esc, tt, word } from '../i18n.js'
import { get, agent, failed } from '../api.js'
import { $, on, row, mark, act, empty, menu, problem } from '../ui.js'
import { icon } from '../icons.js'
import { choiceLabel } from '../names.js'
import { stateOf, whereOf } from '../workspaces.js'
import { TERMINAL, of, onChange, objectText, participantText, people, programText, read as readConsent, rule, ruleItems, whoMay } from '../consent.js'
import { accountRows, accountsProblem, mcpButton } from './connectors.js'
import { isIdentityRetired } from './data.js'

export const identity = true
let c = null
let rows = []

// Who is asked first before a command is executed there, as a menu to choose in.
function rulePick(id, object) {
    const found = rule(id, object)
    return !found ? '' : `<button type="button" class="lb" data-act="tools-rule" data-arg="${esc(object)}" aria-haspopup="menu" aria-label="${esc(programText('execute'))}">${esc(whoMay(found))}${found.held ? icon('clock', 12) : ''}${icon('down', 12)}</button>`
}

function commandsHtml(id) {
    const own = rule(id, TERMINAL)
    if (!own) return problem(failed.get('/api/agent/consent'), { title: tt('读不到权限', 'Failed to load the permissions'), retry: 'settings' })
    const who = (own.consenting || []).map(participantText).join(tt('、', ', '))
    return `<div class="sr"><div><b>${esc(programText('execute'))}</b></div><div class="ctl">${rulePick(id, TERMINAL)}</div></div>`
        + `<div class="sr"><div><b>${esc(word('consent', 'who'))}</b></div><div class="ctl"><span class="ro">${esc(who)}</span><button type="button" class="b" data-act="tools-people">${tt('编辑…', 'Edit…')}</button></div></div>`
}

const workspacesHtml = (id) => rows.map((w) => row({
    title: esc(w.title),
    sub: esc(whereOf(w)),
    marks: mark(stateOf(w), w.state === 'disconnected' ? 'prop' : 'eff'),
    actions: rulePick(id, w.workspace) + (w.state === 'disconnected' ? act(tt('连接', 'Connect'), 'workspaces-connect', w.workspace) : act(tt('断开', 'Disconnect'), 'workspaces-disconnect', w.workspace)),
})).join('') || empty(tt('空', 'Empty'))

const head = (title, page) => `<div class="lg"><span>${title}</span>${page ? `<button type="button" class="lb" data-act="settings-jump" data-arg="${page}">${tt('打开页面', 'Open page')}</button>` : ''}</div>`

export async function draw(ctx) {
    c = ctx
    const [got, ch] = await Promise.all([agent.workspaces(ctx.id), ctx.get('/api/agent/channels', { identity: ctx.id }), readConsent(ctx.id)])
    rows = got?.workspaces || []
    const retired = isIdentityRetired(ctx), more = { retired }
    const web = choiceLabel(ctx.spec('search.provider'), ctx.value('search.provider'))
    return `<div data-tools-commands>${commandsHtml(ctx.id)}</div>`
        + head(tt('网络', 'Web'))
        + ctx.setting('access.capabilities', { follows: { web_search: web } })
        + head(tt('工作区', 'Workspaces'))
        + `<div data-tools-workspaces>${got ? workspacesHtml(ctx.id) : problem(failed.get('/api/agent/workspaces'), { title: tt('读不到工作区', 'Failed to load the workspaces'), retry: 'settings' })}</div>`
        + (retired ? '' : `<div class="btns"><button type="button" class="b" data-act="workspaces-folder">${tt('打开文件夹…', 'Open folder…')}</button><button type="button" class="b" data-act="workspaces-ssh">${tt('连接 SSH…', 'Connect SSH…')}</button></div>`)
        + head(tt('MCP 服务', 'MCP servers'), 'mcp')
        + (ch ? (accountRows(ctx, ch, { ...more, mcp: true }) || empty(tt('空', 'Empty'))) + (retired ? '' : mcpButton()) : accountsProblem())
        + head(tt('渠道', 'Channels'), 'channels')
        + (ch ? accountRows(ctx, ch, { ...more, mcp: false, plain: true }) || empty(tt('空', 'Empty')) : accountsProblem())
}

export function actions() {
    const at = () => ({ identity: c.id, onOpened: () => c.reload() })
    const found = (n) => rows.find((w) => w.workspace === n.dataset.arg)
    const titleOf = (object) => rows.find((w) => w.workspace === object)?.title || objectText(c.id, object)
    on('tools-rule', (n) => menu(n, ruleItems(c.id, n.dataset.arg, titleOf(n.dataset.arg)), { align: 'end', label: programText('execute') }))
    on('tools-people', () => people(c.id, TERMINAL, objectText(c.id, TERMINAL)))
    on('workspaces-folder', () => c.app.openWorkspaceFolder(at()))
    on('workspaces-ssh', () => c.app.openWorkspaceSsh(at()))
    on('workspaces-connect', (n) => c.app.reconnectWorkspace(found(n), at()))
    on('workspaces-disconnect', async (n) => { await c.app.disconnectWorkspace(found(n), { identity: c.id }); c.reload() })
    // What is decided here or anywhere else shows here at once.
    onChange((id) => {
        const box = $('.pg-settings [data-tools-commands]')
        if (!box || !c || id !== c.id || !of(id).objects.length) return
        const focus = box.closest('.pane').querySelector('[data-act="tools-rule"]:focus, [data-act="tools-people"]:focus'), key = focus && [focus.dataset.act, focus.dataset.arg]
        box.innerHTML = commandsHtml(id)
        const list = $('.pg-settings [data-tools-workspaces]')
        if (rows.length) list.innerHTML = workspacesHtml(id)
        if (key) [...box.closest('.pane').querySelectorAll(`[data-act="${key[0]}"]`)].find((one) => one.dataset.arg === key[1])?.focus({ preventScroll: true })
    })
}
