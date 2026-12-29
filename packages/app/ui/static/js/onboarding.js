// Choosing what the model comes from (/api/app/found, /api/app/onboard, /api/app/acp): the first step of the first run,
// whose second is the card by which every agent is made (new_agent.js), and the same dialog wherever a model is added.
//
// One list. The external agents people use most, each by the name of its account, with whether it is here and signed in;
// a key and a local model that were found; an API key to type; and under "More" the rest of the ACP Registry, in the same
// rows. The button is what the chosen one needs next: install, sign in, or go on, which connects to it once and keeps it
// only when it answers. All of that happens here: an agent is installed by the host and signed in to through itself, on
// the page it opens. What is not chosen now is chosen later wherever a model is lacking.
import { esc, tt, modelName, word } from './i18n.js'
import { get, post } from './api.js'
import { $$, dialog, closeDialog, radios, refocus, press, steps, selectTriggerHtml, wireSelect } from './ui.js'
import { icon } from './icons.js'
import * as models from './models.js'
import { newAgent, newAgentSteps } from './new_agent.js'
import { WORDS } from './words.js'

const WAIT = (ms) => new Promise((done) => setTimeout(done, ms))

// What the host found; asked again for a few seconds while it does not answer yet (a host
// that is still starting must not look like "nothing to set up").
export async function found() {
    for (let i = 0; i < 12; i++) {
        const f = await get('/api/app/found')
        if (f) return f
        await WAIT(500)
    }
    return null
}

export async function needed() {
    const f = await found()
    return !!f && !!f.needed
}

// Why a source is not there to be used, and what to do, by the code of the failure: what the host says of it is for a log.
export function failure(r, name) {
    const said = (r && r.data && r.data.code ? r.data : r) || {}
    if (said.code === 'unreachable') return [said.error, said.fix]
    const code = Object.hasOwn(WORDS['source failed'], said.code || '') ? said.code : 'failed'
    return [word('source failed', code, { name }), word('source next', code)]
}

const ORDER = ['ready', 'installed', 'checking', 'not signed in', 'not installed']
export const agentState = (a) => a.installed === false ? 'not installed' : a.signed_in === false ? 'not signed in'
    : a.signed_in ? 'ready' : a.checking ? 'checking' : 'installed'
const agentRow = (a) => ({
    kind: 'agent', provider: a.provider, model: a.model || 'default', name: a.name, title: a.account || a.name,
    sub: a.account && a.account !== a.name ? a.name : '', state: agentState(a), page: a.standalone ? '' : a.page || '',
})
// The rows of the list: what can be used as it is comes first, and an API key to type last.
export function sources(f) {
    const agents = (f.agents || []).map(agentRow)
    const keys = (f.keys || []).map((k) => ({
        kind: 'key', provider: k.provider, model: k.model || '', ask: !k.model, name: k.name, title: models.providerDisplay(k.provider, k.name).vendor,
        sub: k.model ? `API Key · ${modelName(k.model)}` : 'API Key', state: 'ready',
    }))
    const local = (f.local || []).slice(0, 3).map((m) => ({ kind: 'local', provider: m.provider, model: m.model, name: 'Ollama', title: m.model, sub: 'Ollama', state: 'ready' }))
    return [...agents, ...keys, ...local].sort((a, b) => ORDER.indexOf(a.state) - ORDER.indexOf(b.state)).concat({ kind: 'fresh', title: 'API Key', sub: '', state: '' })
}

export async function modelDialog(app, { first = false, setDefault = first, provider: wantProvider = '', model: wantModel = '', after, back } = {}) {
    const [got, offered] = await Promise.all([found(), first && !app.identity.id ? get('/api/agent/presets') : null])
    const f = got || { agents: [], keys: [], local: [], providers: [] }
    const providers = f.providers || []
    let rows = sources(f), others = null, more = false, touched = false
    let prefillProvider = '', prefillModel = wantModel && wantModel !== 'default' ? wantModel : ''
    let chosen = rows[0]
    if (wantProvider) {
        const row = rows.find((o) => o.provider === wantProvider && (!prefillModel || !o.model || o.model === prefillModel))
        if (row) chosen = row
        else if (providers.some((p) => p.id === wantProvider)) { chosen = rows.find((o) => o.kind === 'fresh'); prefillProvider = wantProvider }
    }
    const question = tt('选择模型', 'Choose a model')
    const showDefaultToggle = !first && !setDefault
    const d = dialog(`${offered ? steps(newAgentSteps(offered), 0) : ''}<h5>${question}</h5>
<div class="src-list" role="radiogroup" aria-label="${esc(question)}"></div>
<button type="button" class="src-more" data-more aria-expanded="false">${tt('更多', 'More')}</button>
${showDefaultToggle ? `<label class="check opt-default"><input type="checkbox" data-set-default><span>${tt('同时设为全局默认模型', 'Also set as global default model')}</span></label>` : ''}
<div class="kept" hidden></div>
<div class="src-said" role="status"></div>
<div class="row">${first ? `<button type="button" class="btn quiet" data-later>${tt('稍后再选', 'Choose later')}</button>` : `<button type="button" class="btn quiet" data-cancel>${tt('取消', 'Cancel')}</button>`}<button type="button" class="btn" data-try data-default></button></div>`, {
        onClose: () => { stopWaiting(); cleanupExtra(); cleanupKept() },
        onEscape: () => back && (back(), true),
    })
    d.classList.add('model-setup')
    let extraState = null
    let keptCb = null
    let lastCatalog = { provider: '', models: [] }
    let turn = 0, waiting = ''
    const list = d.querySelector('.src-list')
    const extra = document.createElement('div')
    extra.className = 'opt-extra'
    const defaultCb = d.querySelector('[data-set-default]')
    const wantsDefault = () => (!!setDefault || !!(defaultCb && defaultCb.checked))
    const btn = d.querySelector('[data-try]'), res = d.querySelector('.src-said'), later = d.querySelector('[data-later]'), cancel = d.querySelector('[data-cancel]')
    const keptBox = d.querySelector('.kept')
    const say = (text, busy = true) => { res.innerHTML = text ? `${busy ? '<span class="spin"></span>' : ''}${esc(text)}` : '' }
    const failed = ([why, fix]) => { res.innerHTML = `<span class="c-failed">✕ ${esc(why)}</span>${fix ? `<small class="fix">${esc(fix)}</small>` : ''}` }
    const cleanupExtra = () => {
        if (extraState && extraState.debounce) clearTimeout(extraState.debounce)
        if (extraState && extraState.combobox) extraState.combobox.destroy()
        extraState = null
    }
    const cleanupKept = () => {
        if (keptCb) { keptCb.destroy(); keptCb = null }
    }
    // A sign-in waits for its user in the browser: it ends when something else is chosen, or the dialog closes.
    const stopWaiting = () => {
        ++turn
        if (waiting) post('/api/app/acp', { action: 'sign_in_stop', id: waiting })
        waiting = ''
    }
    const label = () => {
        btn.textContent = waiting ? tt('重新登录', 'Sign in again')
            : { 'not installed': tt('安装', 'Install'), 'not signed in': tt('登录', 'Sign in') }[chosen.state] || tt('继续', 'Continue')
    }
    const reset = () => {
        stopWaiting()
        cleanupKept()
        delete btn.dataset.next
        say('')
        keptBox.hidden = true
        keptBox.innerHTML = ''
        d.classList.remove('is-kept')
        label()
    }
    // The list as it is now; what is typed under the chosen row stays.
    const draw = () => {
        const at = document.activeElement, focus = list.contains(at) && !extra.contains(at)
        extra.remove()
        list.innerHTML = [...rows, ...(more ? others || [] : [])].map((o, i) => `<button type="button" class="opt src${o === chosen ? ' on' : ''}" role="radio" aria-checked="${o === chosen}" data-i="${i}"${i || focus ? '' : ' autofocus'}>
<b>${esc(o.title)}${o.sub ? ` <small>${esc(o.sub)}</small>` : ''}</b><span class="src-state" data-state="${o.state}">${o.state ? word('source', o.state) : ''}</span></button>`).join('')
        const on = list.querySelector('.on')
        on.after(extra)
        group.stops()
        if (focus) on.focus()
        label()
    }
    // The source answered and one of its models is kept: which model, and how hard it thinks.
    // Both ACP agents and API providers get a live searchable model selector + themed effort menu.
    const kept = async (entry, asDefault = true) => {
        const source = entry.source || models.sourceLabel(entry), agent = models.isAgent(entry)
        let activeAsDefault = asDefault
        const switchToModel = async (targetModel, prevModel, onFail) => {
            if (!targetModel || targetModel === prevModel) return
            say(tt('正在连接…', 'Connecting…'))
            const r = await post('/api/app/onboard', { provider: entry.provider, model: targetModel, base_url: entry.base_url || null, set_default: activeAsDefault })
            if (r.ok && r.data && r.data.ok) {
                activeAsDefault = r.data.default_updated !== false
                say('')
                if (activeAsDefault) {
                    await post('/api/app/settings', { model: { reasoning_effort: 'default' } })
                }
                const cached = lastCatalog.provider === r.data.provider ? lastCatalog.models : null
                drawKept(r.data, cached)
            } else {
                if (onFail) onFail()
                failed(failure(r, source))
            }
        }
        const drawKept = (m, list) => {
            cleanupKept()
            keptBox.hidden = false
            d.classList.add('is-kept')
            const hasEfforts = (m.efforts || []).length > 0
            const modelCtl = agent
                ? (list && list.length > 1
                    ? selectTriggerHtml({
                        value: m.model || '',
                        label: models.modelLabel(m),
                        attrs: `data-km aria-label="${esc(tt('模型', 'Model'))}"`,
                    })
                    : `<b>${esc(models.modelLabel(m))}</b>`)
                : `<div class="mcb-host" data-km-host></div>`
            const effortCtl = hasEfforts
                ? selectTriggerHtml({
                    value: 'default',
                    label: models.effortLabel('default', m),
                    attrs: `data-ke aria-label="${esc(tt('思考强度', 'Reasoning effort'))}"`,
                })
                : `<small>—</small>`
            keptBox.innerHTML = `<div class="kh"><span>${esc(source)}</span><button type="button" data-other>${tt('换一个来源', 'Another source')}</button></div>
<label><span>${tt('模型', 'Model')}</span>${modelCtl}</label>${activeAsDefault ? `
<label><span>${tt('思考强度', 'Reasoning effort')}</span>${effortCtl}</label>` : ''}`
            keptBox.querySelector('[data-other]').onclick = () => { reset(); list.querySelector('.on').focus() }
            const keBtn = keptBox.querySelector('[data-ke]')
            if (activeAsDefault && keBtn && hasEfforts) {
                const effOpts = ['default', ...m.efforts].map((e) => ({ value: e, label: models.effortLabel(e, m) }))
                wireSelect(keBtn, {
                    options: effOpts,
                    value: 'default',
                    label: tt('思考强度', 'Reasoning effort'),
                    onChange: (val) => post('/api/app/settings', { model: { reasoning_effort: val || 'default' } }),
                })
            }
            if (agent) {
                const kmBtn = keptBox.querySelector('[data-km]')
                if (kmBtn && list && list.length > 1) {
                    const mOpts = list.map((x) => ({
                        value: x.id,
                        label: x.name || modelName(x.id),
                        sub: x.name && x.name !== x.id ? x.id : '',
                    }))
                    const kmCtrl = wireSelect(kmBtn, {
                        options: mOpts,
                        value: m.model || '',
                        label: tt('模型', 'Model'),
                        filter: mOpts.length > 8 ? tt('搜索模型…', 'Search models…') : '',
                        onChange: (val, prev) => {
                            kmCtrl.setDisabled(true)
                            switchToModel(val, prev, () => { kmCtrl.setValue(prev, { silent: true }); kmCtrl.setDisabled(false) })
                        },
                    })
                }
            } else {
                const host = keptBox.querySelector('[data-km-host]')
                if (host) {
                    const cb = models.mountModelCombobox(host, {
                        value: m.model || '',
                        ariaLabel: tt('模型', 'Model'),
                        placeholder: tt('搜索并切换模型…', 'Search and switch model…'),
                        onSelect: (picked) => {
                            if (picked && picked.id && picked.id !== m.model) {
                                switchToModel(picked.id, m.model, () => cb.setValue(m.model || '', { silent: true }))
                            }
                        },
                        onRefresh: () => cb.load(() => catalog(m.provider, { base_url: m.base_url || null })),
                    })
                    keptCb = cb
                    if (Array.isArray(list) && list.length) {
                        cb.setState({ items: list })
                    } else {
                        cb.load(() => catalog(m.provider, { base_url: m.base_url || null }))
                    }
                }
            }
        }
        const reuse = lastCatalog.provider === entry.provider ? lastCatalog.models : null
        drawKept(entry, reuse)
        if (agent) {
            const got = await models.offered(entry.provider)
            if (d.isConnected && got && (got.models || []).length > 1 && keptBox.querySelector('b')) {
                lastCatalog = { provider: entry.provider, models: got.models }
                drawKept(entry, got.models)
            }
        }
    }
    const showExtra = () => {
        cleanupExtra()
        const o = chosen
        if (o.kind === 'fresh') {
            const initProv = prefillProvider && providers.some((p) => p.id === prefillProvider)
                ? prefillProvider
                : (providers[0] ? providers[0].id : 'openrouter')
            prefillProvider = ''
            const initModel = prefillModel
            prefillModel = ''
            const providerOptions = providers.map((p) => {
                const meta = models.providerDisplay(p.id, p.name)
                return { value: p.id, label: meta.kind === 'custom' ? meta.via : meta.kind === 'key' ? meta.vendor : meta.title }
            })
            extra.innerHTML = `<div class="opt-form">
<label><span>${tt('提供方', 'Provider')}</span>${selectTriggerHtml({ value: initProv, attrs: `data-p aria-label="${esc(tt('提供方', 'Provider'))}"` })}</label>
<label data-url-row hidden><span>${tt('接口地址', 'Base URL')}</span><input class="field" data-u aria-label="${esc(tt('接口地址', 'Base URL'))}" placeholder="https://…/v1" spellcheck="false"></label>
<label data-key-row><span>API Key</span><input class="field" data-k type="password" autocomplete="off" aria-label="API Key"><a class="src-key" data-key-page target="_blank" rel="noopener noreferrer" data-external="1">${tt('获取 Key', 'Get a key')}${icon('external', 13)}</a></label>
<label><span>${tt('模型', 'Model')}</span><div class="mcb-host" data-m-host></div></label>
</div>`
            const pBtn = extra.querySelector('[data-p]')
            const urlRow = extra.querySelector('[data-url-row]')
            const keyRow = extra.querySelector('[data-key-row]')
            const keyPage = extra.querySelector('[data-key-page]')
            const uEl = extra.querySelector('[data-u]')
            const kEl = extra.querySelector('[data-k]')
            const mHost = extra.querySelector('[data-m-host]')
            let lastFetchSig = ''

            const state = { provider: initProv, combobox: null, debounce: null }
            extraState = state

            const loadModels = (force = false) => {
                const pid = state.provider
                const spec = providers.find((x) => x.id === pid) || {}
                const baseVal = urlRow.hidden ? '' : uEl.value.trim()
                const keyVal = keyRow.hidden ? '' : kEl.value.trim()
                const savedKey = (f.keys || []).some((x) => x.provider === pid)
                if (pid === 'custom' && !/^https?:\/\/\S+/i.test(baseVal)) {
                    state.combobox.invalidate()
                    state.combobox.setState({ loading: false, items: [], error: '', hint: tt('填写接口地址后自动获取模型列表', 'Enter a base URL to fetch models') })
                    lastFetchSig = ''
                    return
                }
                const needsKey = pid !== 'openrouter' && pid !== 'ollama' && pid !== 'custom' && !!spec.key_env
                if (needsKey && !keyVal && !savedKey) {
                    state.combobox.invalidate()
                    state.combobox.setState({ loading: false, items: [], error: '', hint: tt('填写 API Key 后自动获取模型列表', 'Enter an API key to fetch models') })
                    lastFetchSig = ''
                    return
                }
                const sig = `${pid}\n${baseVal}\n${keyVal}`
                if (!force && sig === lastFetchSig) return
                lastFetchSig = sig
                state.combobox.load(() => catalog(pid, { base_url: baseVal || null, key: keyVal || null }))
            }

            state.combobox = models.mountModelCombobox(mHost, {
                value: initModel,
                ariaLabel: tt('模型', 'Model'),
                placeholder: tt('搜索关键词或输入模型 ID…', 'Search or enter model ID…'),
                onRefresh: () => loadModels(true),
            })

            const fitProvider = (pid) => {
                state.provider = pid
                const spec = providers.find((x) => x.id === pid) || {}
                urlRow.hidden = (!!spec.base_url && pid !== 'ollama') || pid === 'openrouter'
                keyRow.hidden = !spec.key_env
                keyPage.hidden = !spec.key_page
                if (spec.key_page) keyPage.setAttribute('href', spec.key_page)
                kEl.placeholder = (f.keys || []).some((x) => x.provider === pid)
                    ? tt('已有密钥，留空沿用', 'Key saved; leave empty to keep')
                    : pid === 'custom' ? tt('选填', 'Optional') : spec.key_like || ''
                uEl.placeholder = spec.base_url || 'https://…/v1'
                lastFetchSig = ''
                loadModels(true)
            }

            wireSelect(pBtn, {
                options: providerOptions,
                value: initProv,
                label: tt('提供方', 'Provider'),
                filter: providerOptions.length > 8 ? tt('搜索提供方…', 'Search providers…') : '',
                onChange: (val) => {
                    state.combobox.setValue('', { silent: true })
                    kEl.value = ''
                    fitProvider(val)
                    reset()
                },
            })

            const scheduleLoad = () => {
                if (state.debounce) clearTimeout(state.debounce)
                state.debounce = setTimeout(() => loadModels(false), 400)
            }
            uEl.addEventListener('input', scheduleLoad)
            uEl.addEventListener('blur', () => loadModels(false))
            kEl.addEventListener('input', scheduleLoad)
            kEl.addEventListener('blur', () => loadModels(false))
            fitProvider(initProv)
        } else if (o.ask) {
            const initModel = prefillModel || o.model || ''
            prefillModel = ''
            extra.innerHTML = `<div class="opt-form"><label><span>${tt('模型', 'Model')}</span><div class="mcb-host" data-m-host></div></label></div>`
            const load = () => cb.load(() => catalog(o.provider))
            const cb = models.mountModelCombobox(extra.querySelector('[data-m-host]'), {
                value: initModel,
                ariaLabel: tt('模型', 'Model'),
                placeholder: tt('搜索关键词或输入模型 ID…', 'Search or enter model ID…'),
                onRefresh: load,
            })
            extraState = { combobox: cb }
            load()
        } else if (o.state === 'not signed in' && o.ways?.length > 1) {
            o.way ||= o.ways[0].id
            extra.innerHTML = `<div class="presets src-ways">${o.ways.map((w) => `<button type="button" class="preset${w.id === o.way ? ' on' : ''}" aria-pressed="${w.id === o.way}" data-way="${esc(w.id)}">${esc(w.name)}</button>`).join('')}</div>`
            $$('[data-way]', extra).forEach((b) => { b.onclick = () => {
                o.way = b.dataset.way
                $$('[data-way]', extra).forEach((x) => { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', x === b) })
                reset()
            } })
        } else extra.innerHTML = ''
    }
    const catalog = async (provider, given = {}) => {
        const got = await models.fetchCatalog({ provider, ...given })
        if (got.ok) lastCatalog = { provider, models: got.models }
        else got.error = tt('没有取到模型列表，可以直接填模型 ID', 'No model list. Enter a model ID')
        return got
    }
    const choose = (o) => { touched = true; chosen = o; showExtra(); reset(); draw(); if (extra.innerHTML) extra.scrollIntoView({ block: 'nearest' }) }
    const group = radios(list, (b) => choose([...rows, ...(others || [])][Number(b.dataset.i)]), { enter: true })
    // What is still being found out, or installed on its maker's page, is asked again until it is known.
    const look = async (again) => {
        while (d.isConnected && again()) {
            await WAIT(800)
            const now = d.isConnected && await get('/api/app/found')
            if (!now) continue
            const before = new Map(rows.map((o) => [o.provider + '/' + o.model, o]))
            rows = sources(now).map((o) => {
                const was = before.get(o.provider + '/' + o.model)
                // what was learned here is newer than what the host had found before it
                return was && was.known ? was : Object.assign(was || {}, o)
            })
            if (!touched) chosen = rows[0]
            else if (chosen.kind === 'fresh') chosen = rows.find((o) => o.kind === 'fresh')
            else chosen = [...rows, ...(others || [])].find((o) => o.provider === chosen.provider && o.model === chosen.model) || rows[0]
            if (!extra.querySelector('.opt-form')) showExtra()
            draw()
        }
    }
    showExtra()
    draw()
    refocus(d)
    look(() => rows.some((o) => o.state === 'checking'))

    d.querySelector('[data-more]').onclick = async (e) => {
        const toggle = e.currentTarget
        more = !more
        toggle.setAttribute('aria-expanded', more)
        if (more && !others) {
            say(tt('正在读取…', 'Loading…'))
            const got = await get('/api/app/acp', { registry: 1 })
            if (!d.isConnected) return
            if (!got) { more = false; toggle.setAttribute('aria-expanded', false); return failed(failure({ code: 'network' }, tt('外部 Agent 目录', 'the list of external agents'))) }
            others = (got.agents || []).filter((a) => a.runs_here !== false && !rows.some((o) => o.provider === a.id))
                .map((a) => agentRow({ ...a, provider: a.id, installed: a.state !== 'available', standalone: true }))
            say('')
        }
        if (!more && others?.includes(chosen)) return choose(rows[0])
        draw()
        if (more) list.querySelector(`[data-i="${rows.length}"]`)?.scrollIntoView({ block: 'center' })
    }
    if (later) later.onclick = () => { closeDialog(); if (app.modelHint) app.modelHint() }
    if (cancel) cancel.onclick = back || closeDialog

    const became = (o, state) => { Object.assign(o, { state, known: true }); if (chosen === o) showExtra(); draw(); btn.focus() }
    // Whether its user is signed in is for the agent to say: it is started once, and asked nothing.
    const settle = async (o) => {
        const mine = turn
        const r = await post('/api/app/acp', { action: 'test', id: o.provider })
        if (mine !== turn || !d.isConnected) return
        if (!r.ok && r.code !== 'not_signed_in') return failed(failure(r, o.title))
        say('')
        became(o, r.ok ? 'ready' : 'not signed in')
    }
    const install = async (o) => {
        if (o.page) {
            window.open(o.page, '_blank', 'noopener')
            say(tt('装好后这一行会变', 'This row changes once it is installed'))
            return look(() => chosen === o && o.state === 'not installed')
        }
        say(tt(`正在安装 ${o.title}…`, `Installing ${o.title}…`))
        const mine = turn
        const r = await post('/api/app/acp', { action: 'add', id: o.provider })
        if (mine !== turn || !d.isConnected) return
        if (!r.ok) return failed(failure(r, o.title))
        Object.assign(o, { state: 'installed', known: true })
        return settle(o)
    }
    const signIn = async (o) => {
        stopWaiting()
        const mine = turn
        say(tt('正在打开登录网页…', 'Opening the sign-in page…'))
        if (!o.ways) {
            const r = await post('/api/app/acp', { action: 'sign_in', id: o.provider })
            if (mine !== turn || !d.isConnected) return
            if (!r.ok || !r.data.result?.length) return failed(failure(r.ok ? { code: 'sign_in_failed' } : r, o.title))
            o.ways = r.data.result
            if (o.ways.length > 1) { say(''); showExtra(); return extra.querySelector('.on').focus() }
        }
        waiting = o.provider
        label()
        say(tt('在打开的网页里完成登录…', 'Finish signing in on the page that opened…'))
        post('/api/app/acp', { action: 'sign_in', id: o.provider, method: o.way || o.ways[0].id }).then((r) => {
            if (mine !== turn || !d.isConnected) return
            waiting = ''
            label()
            if (!r.ok) return failed(failure(r, o.title))
            say('')
            if (later) later.hidden = true
            became(o, 'ready')
        })
    }
    const connect = async (o) => {
        const body = { provider: o.provider, model: o.model, ...(o.name ? { name: o.name } : {}) }
        let name = o.title
        if (o.kind === 'fresh') {
            const kEl = extra.querySelector('[data-k]'), uEl = extra.querySelector('[data-u]')
            body.provider = extraState.provider
            const meta = models.providerDisplay(body.provider)
            name = meta.kind === 'custom' ? meta.via : meta.vendor
            body.key = kEl.closest('[hidden]') ? '' : kEl.value.trim()
            body.base_url = uEl.closest('[hidden]') ? null : uEl.value.trim() || null
            const spec = providers.find((p) => p.id === body.provider) || {}
            if (spec.key_page && !body.key && !(f.keys || []).some((k) => k.provider === body.provider)) { failed(failure({ code: 'no_key' }, name)); return kEl.focus() }
        }
        if (o.kind === 'fresh' || o.ask) {
            body.model = extraState.combobox.value || o.model
            if (!body.model) {
                failed([tt('还没有选模型', 'No model chosen')])
                return extraState.combobox.focus()
            }
            extraState.combobox.close()
        }
        body.set_default = wantsDefault()
        say(tt(`正在连接 ${name}…`, `Connecting to ${name}…`))
        const mine = turn
        const r = await post('/api/app/onboard', body)
        if (mine !== turn || !d.isConnected) return
        if (!r.ok || !r.data.ok) {
            const code = r.ok ? r.data.code : r.code
            if (o.kind === 'agent' && code === 'not_signed_in') { say(''); o.ways = r.data?.sign_in; return became(o, 'not signed in') }
            return failed(failure(r, name))
        }
        if (first && !app.identity.id) return newAgent(app, { first })
        const asDefault = r.data.default_updated !== false
        say('')
        btn.textContent = tt('完成', 'Done'); btn.dataset.next = '1'
        btn.focus()
        kept(r.data, asDefault)
    }
    press(btn, () => {
        if (btn.dataset.next) { if (first) post('/api/app/onboarded', {}); closeDialog(); if (app.modelHint) app.modelHint(); return after && after() }
        const act = { 'not installed': install, 'not signed in': signIn }[chosen.state] || connect
        return act(chosen)
    })
    return d
}


// The first run: what is lacking of a model and an agent, in this order.
export async function start(app) {
    if (await needed()) await modelDialog(app, { first: true })
    else if (!app.identity.id) await newAgent(app, { first: true })
}
