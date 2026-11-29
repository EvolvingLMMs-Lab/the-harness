// Settings › Models & Providers (Global): default model & reasoning effort with unified
// auto-save, provider model catalog, detected local/CLI providers, and adding new providers.
// Per-identity model overrides live in Identity › Profile & Persona.
import { esc, tt } from '../i18n.js'
import { post, failed } from '../api.js'
import { $, on, dialog, closeDialog, press, confirm, said, toast, flash, row, mark, act, empty, problem } from '../ui.js'
import { icon } from '../icons.js'
import { signInOffer } from '../onboarding.js'
import * as models from '../models.js'

export const identity = false
let c = null
let found = null, status = null, list = []

const shown = (m) => models.modelLabel(m)
const provider = (id) => ((status && status.providers) || []).find((p) => p.id === id)
const has = (p) => list.some((x) => x.provider === p)

export async function draw(ctx) {
    c = ctx
    const [s, got, f] = await Promise.all([ctx.get('/api/app'), ctx.get('/api/app/models'), ctx.get('/api/app/found')])
    if (!got) return problem(failed.get('/api/app/models'), { title: tt('无法加载模型列表', 'Failed to load models'), retry: 'settings' })
    status = s || {}; list = got.models || []; found = f || { agents: [], keys: [], local: [] }
    const llm = status.llm || {}
    const usable = list.filter((m) => m.enabled !== false)
    const groups = models.bySource(usable)
    const option = (m, chosen) => `<option value="${esc(m.id)}"${chosen ? ' selected' : ''}>${esc(shown(m))}</option>`
    const grouped = (chosen, more) => groups.map((g) => `<optgroup label="${esc(g.label)}">${g.models.map((m) => option(m, m.id === chosen)).join('')}${more ? `<option value="more:${esc(g.provider)}">${esc(tt('浏览更多模型…', 'Browse more models…'))}</option>` : ''}</optgroup>`).join('')
    const state = llm.ready === false ? mark(tt('不可用', 'unavailable'), 'prop') : llm.model ? mark(tt('可用', 'ready'), 'eff') : ''
    const main = `<div class="lg">${tt('全局默认模型', 'Default model')}</div>`
        + (usable.length ? `<div class="model-defaults" data-main>`
            + `<div class="sr" data-default-row><div><b id="mm-default">${tt('默认模型', 'Default model')} ${state}</b><small data-default-status></small></div><div class="ctl"><select aria-labelledby="mm-default" data-default-model data-was="${esc(llm.id || '')}">${llm.id && !usable.some((m) => m.id === llm.id) ? `<option value="" selected>${esc(shown(llm) || tt('未选择', 'none selected'))}</option>` : ''}${grouped(llm.id, true)}</select></div></div>`
            + `<div class="sr" data-effort-row><div><b id="mm-effort">${tt('思考强度', 'Reasoning effort')}</b></div><div class="ctl"><select aria-labelledby="mm-effort" data-default-effort data-was="${esc(ctx.value('model.reasoning_effort') || 'default')}"></select></div></div>`
            + `</div>`
            : empty(tt('暂无可用模型', 'No models configured'), ''))
        + ctx.setting('model.max_output_tokens') + ctx.setting('model.checker') + ctx.setting('model.vision')

    const all = models.bySource(list)
    const saved = all.map((g) => {
        const hasNamed = g.models.some((m) => m.model && m.model !== 'default')
        const visible = g.models.filter((m) => !(hasNamed && m.model === 'default' && m.id !== llm.id))
        return `<div class="lg">${esc(g.source)} ${mark(g.via, g.kind === 'plan' ? 'eff' : 'none')}</div>`
            + visible.map((m) => row({
                title: esc(models.modelLabel(m, { inGroup: true })),
                sub: esc([m.model && m.model !== 'default' ? m.model : '', (m.efforts || []).length ? tt(`思考强度：${m.efforts.map(models.effortLabel).join('、')}`, `effort: ${m.efforts.map(models.effortLabel).join(', ')}`) : tt('思考强度不可调', 'no effort levels')].filter(Boolean).join(' · ')),
                marks: (m.id === llm.id ? mark(tt('默认', 'default'), 'own') : '') + (m.enabled === false ? mark(tt('已停用', 'off'), 'off') : ''),
                actions: act(m.enabled === false ? tt('启用', 'Enable') : tt('停用', 'Disable'), 'model-enable', m.id, { more: `data-on="${m.enabled === false ? 1 : 0}"` })
                    + act(tt('移除', 'Remove'), 'model-remove', m.id, { danger: true }),
            })).join('')
            + `<div class="btns"><button type="button" class="b" data-act="model-more" data-arg="${esc(g.provider)}" data-source="${esc(g.label)}">${icon('plus', 14)}${esc(tt('浏览更多模型…', 'Browse more models…'))}</button></div>`
    }).join('') || `<div class="lg">${tt('模型', 'Models')}</div>` + empty(tt('暂无已保存模型', 'No saved models'))

    const source = (title, sub, p, m, note) => row({ title: esc(title), sub: esc(sub), marks: note || '',
        actions: act(tt('添加…', 'Add…'), 'model-add', '', { more: `data-provider="${esc(p)}" data-model="${esc(m || '')}"` }) })
    const agentMark = (a) => a.installed === false && a.standalone ? mark(tt('可安装', 'can be installed'), 'none') : a.installed === false ? mark(tt('未安装', 'not installed'), 'off') : a.signed_in === true ? mark(tt('已登录', 'signed in'), 'eff') : a.signed_in === false ? mark(tt('未登录', 'not signed in'), 'prop') : ''
    const agents = (found.agents || []).filter((a) => (a.installed !== false || a.standalone) && !has(a.provider)).map((a) => {
        const meta = models.providerDisplay(a.provider, a.name)
        return source(meta.title, '', a.provider, a.model || 'default', agentMark(a))
    })
    const keys = (found.keys || []).filter((k) => !has(k.provider)).map((k) => {
        const meta = models.providerDisplay(k.provider, k.name)
        return source(meta.vendor, k.kept ? '' : k.key_env, k.provider, k.model, mark('API Key', 'none'))
    })
    const local = (found.local || []).filter((l) => !has(l.provider)).map((l) => source(`Ollama · ${l.model}`, tt('本地', 'Local'), l.provider, l.model, ''))
    const here = [...agents, ...keys, ...local].length ? `<div class="lg">${tt('可连接的提供方', 'Available providers')}</div>` + [...agents, ...keys, ...local].join('') : ''
    const absent = (found.agents || []).filter((a) => a.installed === false && !a.standalone).map((a) => {
        const meta = models.providerDisplay(a.provider, a.name)
        return row({ title: esc(meta.title), marks: agentMark(a), actions: '' })
    })
    const others = `<div class="lg">${tt('更多提供方', 'More providers')}</div>` + absent.join('')
        + row({ title: tt('ACP 公开目录里的其它代理', 'Other agents in the ACP Registry'), sub: '', marks: '',
            actions: act(tt('打开连接与扩展…', 'Open Integrations…'), 'model-connectors', '') })
        + `<div class="btns"><button type="button" class="b" data-act="model-add">${icon('plus', 14)}${tt('添加提供方…', 'Add provider…')}</button></div>`
    return main + saved + here + others
}

async function applyDefaultModel(base, effort, statusNode) {
    const prev = base.dataset.was || ''
    const nextId = base.value
    if (!nextId || nextId === prev) return
    const m = list.find((x) => x.id === nextId)
    if (!m) return
    const busy = ((await c.get('/api/agent/life', { identity: c.app.identity.id })) || {}).busy || []
    if (busy.length) {
        const go = await confirm({
            title: tt('当前有任务正在运行，确定切换模型？', 'Tasks are running. Switch model now?'),
            text: tt(`${busy.length} 个对话正在运行；下一次调用将切换至新模型。`, `${busy.length} chat${busy.length === 1 ? '' : 's'} running; the new model takes effect on the next call.`),
            yes: tt('切换', 'Switch'), no: tt('取消', 'Cancel'),
        })
        if (!go) { base.value = prev; return }
    }
    base.disabled = true
    if (statusNode) statusNode.innerHTML = `<span class="spin"></span>${tt('正在测试连接…', 'Testing connection…')}`
    const r = await post('/api/app/onboard', { provider: m.provider, model: m.model, base_url: m.base_url || null })
    base.disabled = false
    if (!(r.ok && r.data && r.data.ok)) {
        base.value = prev
        const why = (r.data && (r.data.detail || r.data.error)) || r.error || tt('未收到响应', 'No response')
        if (statusNode) statusNode.innerHTML = `<span class="c-failed">✕ ${esc(why)}</span>`
        flash(base.parentElement, why, { error: true, fix: (r.data && r.data.fix) || r.fix || '' })
        return
    }
    base.dataset.was = nextId
    if (statusNode) statusNode.textContent = ''
    flash(base.parentElement, tt('已保存', 'Saved'))
    await c.app.modelHint()
    c.reload()
}

export function wire(ctx, pane) {
    const box = pane.querySelector('[data-main]')
    if (!box) return
    const base = box.querySelector('[data-default-model]')
    const effort = box.querySelector('[data-default-effort]')
    const statusNode = box.querySelector('[data-default-status]')
    const levels = () => {
        const m = list.find((x) => x.id === base.value) || {}, hasLevels = (m.efforts || []).length > 0
        const cur = effort.value || effort.dataset.was || 'default'
        const keep = hasLevels && m.efforts.includes(cur) ? cur : 'default'
        effort.innerHTML = ['default', ...(m.efforts || [])].map((e) => `<option value="${esc(e)}"${e === keep ? ' selected' : ''}>${esc(models.effortLabel(e))}</option>`).join('')
        effort.disabled = !hasLevels
    }
    base.onchange = async () => {
        if (base.value.startsWith('more:')) {
            const p = base.value.slice(5), g = models.bySource(list).find((x) => x.provider === p)
            base.value = base.dataset.was || ''
            return models.more(p, g ? g.source : p, {
                then: async (kept) => {
                    await c.reload()
                    const fresh = $('.pg-settings [data-default-model]')
                    if (fresh && kept && kept.id) { fresh.value = kept.id; await applyDefaultModel(fresh, $('.pg-settings [data-default-effort]'), $('.pg-settings [data-default-status]')) }
                },
            })
        }
        levels()
        await applyDefaultModel(base, effort, statusNode)
    }
    effort.onchange = async () => {
        const prev = effort.dataset.was || 'default'
        const val = effort.value
        effort.disabled = true
        const r = await ctx.save('model.reasoning_effort', val)
        effort.disabled = false
        if (!r.ok) { effort.value = prev; return flash(effort.parentElement, r.error || tt('保存失败', 'Failed to save'), { error: true, fix: r.fix || '' }) }
        effort.dataset.was = val
        flash(effort.parentElement, tt('已保存', 'Saved'))
        await ctx.app.modelHint()
    }
    levels()
}

async function add(given = {}) {
    const providers = (status && status.providers) || []
    const agents = ((found && found.agents) || []).filter((a) => a.installed !== false || a.standalone)
    const d = dialog(`<h5>${tt('添加提供方', 'Add provider')}</h5>
<label><span>${tt('提供方', 'Provider')}</span><select class="field" data-p>${agents.length ? `<optgroup label="${tt('订阅账号（CLI）', 'Subscription (CLI)')}">${agents.map((a) => `<option value="${esc(a.provider)}">${esc(models.providerDisplay(a.provider, a.name).title)}</option>`).join('')}</optgroup>` : ''}<optgroup label="${tt('API Key / 本地模型', 'API Key / Local')}">${providers.map((p) => { const meta = models.providerDisplay(p.id, p.name); return `<option value="${esc(p.id)}">${esc(meta.kind === 'key' ? meta.vendor : meta.title)}</option>` }).join('')}</optgroup></select></label>
<label><span>${tt('模型', 'Model')}</span><input class="field" data-m list="model-ids" autocomplete="off" spellcheck="false"><datalist id="model-ids"></datalist></label>
<label data-url-row><span>${tt('接口地址', 'Base URL')}</span><input class="field" data-u placeholder="http://…/v1" spellcheck="false"></label>
<label data-key-row><span>API Key</span><input class="field" data-k type="password" autocomplete="off"></label>
<p class="note" data-note></p>
<div class="row"><span class="res" role="status"></span><button type="button" class="btn quiet" data-no>${tt('取消', 'Cancel')}</button><button type="button" class="btn quiet" data-test>${tt('测试', 'Test')}</button><button type="button" class="btn" data-default>${tt('添加并设为默认', 'Add & set default')}</button></div>`)
    const p = d.querySelector('[data-p]'), m = d.querySelector('[data-m]'), u = d.querySelector('[data-u]'), k = d.querySelector('[data-k]'), res = d.querySelector('.res'), note = d.querySelector('[data-note]')
    const fit = async () => {
        const agent = p.value.startsWith('acp:'), spec = provider(p.value) || {}
        d.querySelector('[data-url-row]').hidden = agent || (!!spec.base_url && p.value !== 'ollama') || p.value === 'openrouter'
        d.querySelector('[data-key-row]').hidden = agent || !spec.key_env
        const kept = ((found && found.keys) || []).find((x) => x.provider === p.value)
        k.placeholder = kept ? tt('已有密钥，留空沿用', 'Key saved; leave empty to keep') : (spec.key_env || '')
        u.placeholder = spec.base_url || 'http://…/v1'
        note.textContent = agent ? '' : spec.note || ''
        res.innerHTML = ''
        const asked = p.value
        const got = agent ? null : await c.get('/api/app/models/catalog', { provider: asked })
        if (d.isConnected && got && p.value === asked) d.querySelector('datalist').innerHTML = (got.models || []).slice(0, 400).map((x) => `<option value="${esc(x.id)}">${esc(x.name || '')}</option>`).join('')
    }
    if (given.provider && [...p.options].some((o) => o.value === given.provider)) p.value = given.provider
    m.value = given.model && given.model !== 'default' ? given.model : p.value.startsWith('acp:') ? 'default' : ''
    p.onchange = () => { m.value = p.value.startsWith('acp:') ? 'default' : ''; fit() }
    fit()
    const body = () => ({ provider: p.value, model: m.value.trim() || (p.value.startsWith('acp:') ? 'default' : ''), base_url: u.value.trim() || null, ...(k.value ? { key: k.value } : {}) })
    const answer = (r, kept, again) => {
        const ok = r.ok && r.data && r.data.ok !== false
        if (ok) res.innerHTML = `<span class="c-done">✓ ${tt(`连接成功${r.data.seconds !== undefined ? ` · ${r.data.seconds} 秒` : ''}${kept ? ' · 已设为默认' : ''}`, `Connected${r.data.seconds !== undefined ? ` · ${r.data.seconds} s` : ''}${kept ? ' · default updated' : ''}`)}</span>`
        else res.innerHTML = `<span class="c-failed">✕ ${esc((r.data && (r.data.detail || r.data.error)) || r.error || tt('未收到响应', 'No response'))}</span><small class="fix">${esc((r.data && r.data.fix) || r.fix || '')}</small>`
        if (!ok) signInOffer(res, p.value, r.data && r.data.sign_in, again)
        return ok
    }
    const missing = () => { if (body().model) return false; res.innerHTML = `<span class="c-failed">✕ ${tt('请先填写模型 ID', 'Enter a model ID first')}</span>`; m.focus(); return true }
    d.querySelector('[data-no]').onclick = closeDialog
    press(d.querySelector('[data-test]'), async () => {
        if (missing()) return
        res.innerHTML = `<span class="spin"></span>${tt('正在测试连接…', 'Testing connection…')}`
        answer(await post('/api/app/model/test', body()), false, () => d.querySelector('[data-test]').click())
    })
    press(d.querySelector('[data-default]'), async () => {
        if (missing()) return
        res.innerHTML = `<span class="spin"></span>${tt('正在测试连接…', 'Testing connection…')}`
        if (!answer(await post('/api/app/onboard', body()), true, () => d.querySelector('[data-default]').click())) return
        await c.app.modelHint()
        setTimeout(() => { if (d.isConnected) closeDialog(); c.reload() }, 600)
    })
}

export function actions() {
    on('model-connectors', () => c.app.openSettings('integrations'))
    on('model-more', (n) => models.more(n.dataset.arg, n.dataset.source, { then: () => c.reload() }))
    on('model-add', (n) => add({ provider: n.dataset.provider, model: n.dataset.model }))
    on('model-enable', async (n) => {
        const r = await post('/api/app/models', { action: 'enable', id: n.dataset.arg, enabled: n.dataset.on === '1' })
        if (!r.ok) return said(r)
        await c.app.modelHint(); return c.reload()
    })
    on('model-remove', async (n) => {
        const m = list.find((x) => x.id === n.dataset.arg)
        if (!(await confirm({ title: tt(`移除“${shown(m)}”？`, `Remove "${shown(m)}"?`), text: tt('使用此模型的对话将回退到默认模型。', 'Chats using this model fall back to the default model.'), yes: tt('移除', 'Remove'), danger: true }))) return
        const r = await post('/api/app/models', { action: 'remove', id: n.dataset.arg })
        if (!r.ok) return said(r)
        await c.app.modelHint(); return c.reload()
    })
}
export const addModel = add
