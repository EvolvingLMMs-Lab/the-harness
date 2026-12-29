// A new agent: one card with what there is to choose, as the host declares it (/api/agent/presets:
// harness_agent.identity.creation). The first run shows it after the model, "New partner" shows it, and both
// send what was chosen to the one route. A field, its name and the choices of a persona are the host's; here is
// only how each kind of field is asked for.
import { Face } from './partner_face.js'
import { faceModel, initialFace, portraitPng, switchFace, validUpload, wornBy } from './partner_recipe.js'
import { editor, fresh, inks, label, nameOf, randomize, uploadError, uploadInput } from './partner_studio.js'
import { esc, language, tt } from './i18n.js'
import { get, post } from './api.js'
import { $$, closeDialog, confirmOver, dialog, ic, press, refocus, steps, toast } from './ui.js'
import { avatarPayload, imageFileToPngDataUrl } from './avatars.js'
import { modelDialog } from './onboarding.js'
import { quotaLimit } from './settings_logic.js'
import * as models from './models.js'

const KIND = { hermes: 'Hermes', openclaw: 'OpenClaw' }
const titled = one => esc(nameOf(one.label))
const isDark = () => document.documentElement.dataset.theme === 'dark'
// The name the look is drawn from: a plan may call its model "default", and is then known by the plan.
const modelName = m => faceModel([m?.model, m?.model_name, m?.name, models.isAgent(m) && m.provider])
// The first run: its steps are the model and the card, by the names that the host has for them.
export const newAgentSteps = ({ title, fields }) => [fields.find(field => field.kind === 'model').label, title].map(nameOf)

// How each kind of field is asked for: its row of the card. `form` is what the card knows.
const ASK = {
    text: (field, form) => `<input class="field" data-field="${field.id}" maxlength="80" value="${esc(form.draft[field.id])}" aria-label="${titled(field)}" placeholder="${titled(field)}">`,
    avatar: (field, form) => portrait(field, form),
    model: (field, form) => `<label><span>${titled(field)}</span>${models.modelTriggerHtml({
        label: models.modelLabel(form.model()) || form.draft.model,
        attrs: `data-model data-value="${esc(form.draft.model)}"`,
    })}</label>`,
    persona: (field, form) => `<div class="ps-text"><span>${titled(field)}${label('persona', tt('帮我写…', 'Write it for me…'))}</span>
        <textarea class="field" rows="4" data-field="${field.id}" aria-label="${titled(field)}" placeholder="${esc(nameOf(field.example))}">${esc(form.draft[field.id])}</textarea></div>`,
    folder: (field, form) => `<div class="ps-workspace"><span>${titled(field)}</span>${label('folder', esc(form.draft[field.id] || tt('选择文件夹…', 'Choose folder…')), `data-value="${field.id}" title="${esc(form.draft[field.id])}"`)}
        ${form.draft[field.id] ? ic('close', tt('清除', 'Clear'), { attrs: `data-ps="unlink" data-value="${field.id}"` }) : ''}</div>`,
    id: (field, form) => `<label><span>${titled(field)}</span><input class="field" data-field="${field.id}" maxlength="64" value="${esc(form.draft[field.id])}" spellcheck="false"></label>`,
    money: (field, form) => `<label><span>${titled(field)}</span><input class="field" data-field="${field.id}" inputmode="decimal" value="${esc(form.draft[field.id])}" placeholder="1–1000"></label>`,
}

function portrait(field, { look, choice }) {
    const colors = choice.colors(), color = choice.color(colors)
    const picture = size => esc(look.upload || Face.url(look.face, size, isDark()))
    return `<button type="button" data-portrait aria-label="${titled(field)}" aria-expanded="false">
        <img alt="" src="${picture(132)}">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M3 7h4l2-3h6l2 3h4v13H3z"/><circle cx="12" cy="13" r="4"/></svg>
      </button>
      <div class="ps-pop" hidden>
        <div class="ps-mini">${label('free', tt('随机形象', 'Shuffle'))}<img alt="" src="${picture(180)}">${label('done', tt('完成', 'Done'))}</div>
        ${!look.upload && color ? `<nav>${colors.map(v => label('mini', esc(nameOf(v)), `data-value="${v.tab}.${v.id}" aria-pressed="${v === color}"`)).join('')}</nav>${inks('tint', color)}` : ''}
        <footer>${label('upload', tt('上传', 'Upload'))}${label('random', tt('生成', 'Generate'))}${label('edit', tt('装扮', 'Customize'))}${uploadInput}</footer>
      </div>`
}

// The choices that a persona is drafted from, each by its kind: one of its options, some of them, or a line.
const personaRow = (one, value) => `<div class="ps-choice" data-one="${esc(one.id)}"><span>${titled(one)}${one.kind === 'some' ? ` <small>${value.length} / ${one.most}</small>` : ''}</span>${
    one.kind === 'text' ? `<input class="field" data-line maxlength="80" value="${esc(value)}" aria-label="${titled(one)}">`
        : `<div role="${one.kind === 'one' ? 'radiogroup' : 'group'}" aria-label="${titled(one)}">${one.options.map(option => {
            const on = one.kind === 'one' ? value === option.id : value.includes(option.id)
            return `<button type="button" class="preset${on ? ' on' : ''}" ${one.kind === 'one' ? `role="radio" aria-checked="${on}"` : `aria-pressed="${on}"`} data-option="${esc(option.id)}">${titled(option)}</button>`
        }).join('')}</div>`}</div>`

// What is sent of what was chosen.
export function chosen(fields, draft, look) {
    const given = Object.fromEntries(fields.filter(field => field.kind !== 'avatar' && String(draft[field.id] || '').trim())
        .map(field => [field.id, field.kind === 'money' ? quotaLimit(draft[field.id]) : String(draft[field.id]).trim()]))
    return { action: 'new', lang: language(), ...given, accessories: wornBy(look.face) }
}

// The first thing on the card that cannot be as it is: [its field, why].
export function wrong(fields, draft, agents = []) {
    const same = (a, b) => String(a || '').trim().toLowerCase() === String(b || '').trim().toLowerCase()
    for (const { id, kind } of fields) {
        const given = String(draft[id] || '').trim()
        if (!given) continue
        if (id === 'name' && agents.some(one => same(one.name, given))) return [id, tt(`已经有一个伙伴叫“${given}”，换一个名字`, `Another agent is called ${given}. Enter another name`)]
        if (kind === 'id' && !/^[A-Za-z0-9][\w-]{0,63}$/.test(given)) return [id, tt('ID 只能有字母、数字、- 和 _', 'An ID has only letters, digits, - and _')]
        if (kind === 'id' && agents.some(one => same(one.id, given))) return [id, tt(`ID ${given} 已经有了，换一个`, `The ID ${given} is taken. Enter another`)]
        if (kind === 'money' && quotaLimit(given) === undefined) return [id, tt('请输入 1–1000，留空为不限', 'Enter 1–1000, or leave it empty for no limit')]
    }
    return null
}

// What is typed of a persona and is in no draft: it stays when another draft is made.
export const ownWords = (text, drafted) => !drafted ? text : text.startsWith(drafted) ? text.slice(drafted.length).trim() : text

export async function newAgent(app, { first = false, initial = {} } = {}) {
    const [offered, got, status, here, there] = await Promise.all([
        get('/api/agent/presets'), get('/api/app/models'), get('/api/app'), get('/api/app/elsewhere'), get('/api/agent/identities'),
    ])
    const { title = {}, fields = [], persona = [] } = offered || {}
    const llm = status?.llm || {}, found = here?.found || [], agents = Array.isArray(there) ? there : there?.identities || []
    let all = got?.models || []
    const draft = initial.draft || Object.fromEntries(fields.map(field => [field.id, '']))
    const traits = initial.traits || Object.fromEntries(persona.map(one => [one.id, one.value]))
    let { more = false, drafted = '', autostart = true } = initial
    const usual = () => models.resolveDefaultEntry(all, { llm })
    const model = () => draft.model ? all.find(m => m.id === draft.model) || { id: draft.model } : usual()
    let look = initial.look || fresh(initialFace(modelName(model())))
    look.face = switchFace(look.face, modelName(model()), look.manual)
    // `page`: the card, or what is open in its place: the choices of a persona, or the look with what is changed of it.
    let busy = false, revision = 0, mini = '', leaving = false, page = 'card', changed = null

    const kept = () => ({ draft, traits, look, more, drafted, autostart })
    const again = (changed = {}) => newAgent(app, { first, initial: { ...kept(), draft: { ...draft, ...changed } } })
    // To another dialog, which comes back to this one.
    const away = go => { leaving = true; go() }
    const seen = background => first && post('/api/app/onboarded', background === undefined ? {} : { background })
    const filled = () => look.manual || Object.values(draft).some(value => String(value).trim())
    // Escape goes back by one: the small editor, a page, the card. What it would lose it asks about first.
    const escape = () => {
        if (busy) return true
        if (page === 'persona') render({ focus: '[data-ps=persona]' })
        else if (page === 'look') {
            if (!changed.manual) render({ focus: '[data-portrait]' })
            else confirmOver({ title: tt('放弃形象的改动？', 'Discard the changes to the look?'), yes: tt('放弃', 'Discard'), no: tt('继续编辑', 'Keep editing'), danger: true })
                .then(yes => yes && render({ focus: '[data-portrait]' }))
        } else if (!$('.ps-pop').hidden) act.done()
        else if (filled()) confirmOver({ title: tt('放弃填写的内容？', 'Discard what you entered?'), yes: tt('放弃', 'Discard'), no: tt('继续填写', 'Keep editing'), danger: true }).then(yes => yes && closeDialog())
        else return false
        return true
    }
    const d = dialog('', { label: nameOf(title), onEscape: escape, onClose: () => { if (!leaving) { seen(); app.modelHint?.() } } })
    const $ = selector => d.querySelector(selector)
    const say = text => { $('.ps-status').textContent = text }
    const failed = text => { $('.ps-status').innerHTML = `<span class="c-failed">✕ ${esc(text)}</span>` }
    // What a request says when it did not do it: that the host is not there, that a folder cannot be the agent's own, or what was not done.
    const unanswered = (r, text) => ({
        unreachable: tt('连不上 The Harness，再试一次', 'No connection to The Harness. Try again'),
        workspace_refused: tt('个人空间不能用这个文件夹，换一个空文件夹', 'This folder cannot be its own folder. Choose an empty one'),
    })[r.code] || text
    // What is wrong is said as it is typed, and there is no making it until it is right.
    const lacking = () => fields.find(field => field.required && !draft[field.id].trim())
    const check = () => {
        const fault = wrong(fields, draft, agents)
        if (fault) failed(fault[1])
        else say('')
        $('[data-create]').disabled = !!(fault || lacking())
    }

    const submit = async () => {
        if (busy || !d.isConnected) return
        const at = lacking()?.id || wrong(fields, draft, agents)?.[0]
        if (at) return $(`[data-field="${at}"]`)?.focus()
        ++revision
        busy = true
        $('[data-create]').setAttribute('aria-busy', 'true')
        say(tt('正在创建…', 'Creating…'))
        const made = await (look.upload ? Promise.resolve() : portraitPng(look.face)).then(
            recipe => post('/api/agent/identity', { ...chosen(fields, draft, look), ...avatarPayload({ upload: look.upload, recipe }) }), () => ({ ok: false }))
        if (!made.ok) {
            busy = false
            $('[data-create]').removeAttribute('aria-busy')
            return failed(unanswered(made, tt('没有创建成功，再试一次', 'It was not created. Try again')))
        }
        const { identity, name, problem } = made.data
        await seen(autostart)
        leaving = true
        closeDialog()
        toast(problem ? tt(`已创建 ${name}，工作区没有打开`, `Created ${name}. The workspace was not opened`) : tt(`已创建 ${name}`, `Created ${name}`), problem ? { error: true } : {})
        await app.agentMade(identity)
    }

    // The choices, and a draft of the text from them.
    const choose = () => {
        ++revision
        const field = fields.find(one => one.kind === 'persona')
        page = 'persona'
        d.onkeydown = null
        d.innerHTML = `<h5>${titled(field)}</h5><div class="ps-body ps-persona"></div><div class="ps-end"><div class="ps-status" role="status"></div>
            <div class="ps-foot">${label('back', tt('返回', 'Back'))}<button type="button" class="btn" data-draft data-default>${tt('生成', 'Write')}</button></div></div>`
        const draw = focus => {
            $('.ps-persona').innerHTML = persona.map(one => personaRow(one, traits[one.id])).join('')
            $$('[data-line]', d).forEach(input => { input.oninput = () => { traits[input.closest('[data-one]').dataset.one] = input.value } })
            if (focus) $(`[data-one="${focus[0]}"] [data-option="${focus[1]}"]`).focus()
        }
        $('.ps-persona').onclick = e => {
            const { option } = e.target.closest('[data-option]')?.dataset || {}
            if (!option) return
            const one = persona.find(each => each.id === e.target.closest('[data-one]').dataset.one)
            const had = traits[one.id]
            if (one.kind === 'one') traits[one.id] = option
            else if (had.includes(option)) traits[one.id] = had.filter(id => id !== option)
            else if (had.length < one.most) traits[one.id] = [...had, option]
            draw([one.id, option])
        }
        $('[data-ps=back]').onclick = () => render({ focus: '[data-ps=persona]' })
        press($('[data-draft]'), async () => {
            const name = fields.find(one => one.kind === 'text')
            const made = await post('/api/agent/presets', { action: 'synthesize', persona: traits, name: draft[name.id], lang: language() })
            if (!d.isConnected || page !== 'persona') return
            if (!made.ok) return failed(unanswered(made, tt('没有写成，再试一次', 'It was not written. Try again')))
            const own = ownWords(draft[field.id], drafted)
            drafted = made.data.text
            draft[field.id] = [drafted, own].filter(Boolean).join('\n\n')
            render({ focus: `[data-field="${field.id}"]` })
        })
        draw()
        $('.ps-persona :is(.on, input)').focus()
    }

    const choice = {
        colors: () => Face.tabs.filter(t => t.id !== 'bangs').flatMap(t => Face.colors(look.face, t.id).map(v => ({ ...v, tab: t.id }))),
        color: colors => colors.find(c => c.tab + '.' + c.id === mini) || colors[0],
    }
    // `open`: with the small editor of the look; `focus`: what has the keyboard, else the name.
    const render = ({ open = false, focus = '' } = {}) => {
        ++revision
        page = 'card'
        const form = { draft, look, choice, model }
        const row = field => ASK[field.kind](field, form)
        const [picture, name] = ['avatar', 'text'].map(kind => fields.find(field => field.kind === kind))
        const rows = fields.filter(field => field !== picture && field !== name)
        d.classList.remove('ps-wide')
        d.classList.add('ps-card')
        d.innerHTML = `${first ? steps(newAgentSteps(offered), 1) : ''}<h5 id="dlg-title"><span>${esc(nameOf(title))}</span>${ic('download', tt('导入', 'Import'), { attrs: 'data-ps="import"' })}</h5>
          ${found.length ? `<button type="button" class="imp" data-ps="import">${esc(tt(`导入本机的 ${KIND[found[0].kind] || found[0].kind}`, `Import ${KIND[found[0].kind] || found[0].kind} from this computer`))}</button>` : ''}
          <div class="ps-body">
            <div class="ps-name">${row(picture)}${row(name)}</div>
            ${rows.filter(field => !field.more).map(row).join('')}
            <button type="button" class="ps-more" data-ps="more" aria-expanded="${more}">${tt('更多', 'More')}</button>
            ${more ? rows.filter(field => field.more).map(row).join('') : ''}
          </div>
          ${first ? `<label class="check ps-auto"><input type="checkbox" data-autostart${autostart ? ' checked' : ''}><span>${tt('开机后继续工作', 'Keep working after restart')}</span></label>` : ''}
          <div class="ps-end"><div class="ps-status" role="status"></div>
          <div class="ps-foot">
            ${label('cancel', first ? tt('稍后', 'Later') : tt('取消', 'Cancel'), 'data-cancel')}
            <button type="button" class="btn" data-create>${tt('创建', 'Create')}</button>
          </div></div>`
        const pop = $('.ps-pop')
        const toggle = on => {
            pop.hidden = !on
            if (on) {
                const trigger = $('[data-portrait]').getBoundingClientRect(), bounds = d.getBoundingClientRect()
                const top = Math.max(bounds.top + 6, Math.min(trigger.bottom + 6, bounds.bottom - pop.getBoundingClientRect().height - 6))
                pop.style.top = (top - trigger.top) + 'px'
                pop.querySelector('[aria-pressed=true]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
            }
            $('[data-portrait]').setAttribute('aria-expanded', String(on))
        }
        if (open) {
            toggle(true)
            pop.querySelector('[data-ps=done]').focus({ preventScroll: true })
        } else (focus && $(focus) || $(`[data-field="${name.id}"]`)).focus({ preventScroll: true })
        check()
        const tint = value => {
            const color = choice.color(choice.colors())
            look.face = Face.tint(look.face, color.tab, color.id, value)
            look.manual = true
            render({ open: true })
        }
        const custom = pop.querySelector('input[type=color]')
        if (custom) custom.onchange = e => tint(e.target.value)
        $$('[data-field]', d).forEach(input => {
            input.oninput = () => {
                draft[input.dataset.field] = input.value
                check()
            }
        })
        if (first) $('[data-autostart]').onchange = e => { autostart = e.target.checked }
        $('[data-ps-upload]').onchange = async e => {
            const file = e.target.files[0]
            if (!file) return
            const id = ++revision
            try {
                if (!validUpload(file)) throw new Error(uploadError())
                const png = await imageFileToPngDataUrl(file, 512)
                if (d.isConnected && id === revision) {
                    look.upload = png
                    look.manual = true
                    render()
                }
            } catch (err) { if (d.isConnected && id === revision) failed(err.message) }
        }
        const trigger = $('[data-model]')
        const another = () => away(() => modelDialog(app, { setDefault: !usual(), back: () => again(), after: async () => { await app.modelHint?.(); again() } }))
        if (trigger) trigger.onclick = () => !all.length ? another() : models.openModelPicker(trigger, {
            modelsList: all, selectedId: model()?.id || '', defaultId: llm.id || '',
            onCatalogModels: list => { all = list },
            onBrowseMore: (provider, source, current) => away(() => models.more(provider, source, { current, onCancel: () => again(), then: one => again(one?.id ? { model: one.id } : {}) })),
            onAddProvider: another,
            onSelect: (one, updated) => {
                if (Array.isArray(updated)) all = updated
                // the one that is used anyway is not a choice: the agent goes on with it when it is changed
                draft.model = one.id === usual()?.id ? '' : one.id
                look.face = switchFace(look.face, modelName(model()), look.manual)
                render({ focus: '[data-model]' })
            },
        })
        d.onkeydown = e => {
            if (e.key === 'Enter' && (e.metaKey || e.ctrlKey || e.target.matches('input.field')) && !e.isComposing) {
                e.preventDefault()
                e.stopPropagation()
                submit()
            } else if (e.key === 'Enter') e.stopPropagation()
        }
        act = {
            cancel: () => closeDialog(),
            import: () => away(() => importDialog(app, { first, back: () => again() })),
            more: () => { more = !more; render({ focus: '[data-ps=more]' }) },
            persona: choose,
            mini: value => { mini = value; render({ open: true }) },
            tint,
            done: () => { toggle(false); $('[data-portrait]').focus() },
            edit: () => {
                ++revision
                page = 'look'
                d.classList.replace('ps-card', 'ps-wide')
                d.onkeydown = null
                changed = { ...structuredClone(look), manual: false }
                const back = () => render({ focus: '[data-portrait]' })
                editor(d, changed, { title: draft[name.id].trim() || tt('装扮', 'Customize'), onSave: () => { if (changed.manual) look = changed; back() }, onBack: back })
                refocus(d)
            },
            random: () => { look = { ...fresh(randomize(look.face, modelName(model()))), manual: true }; render({ open: true }) },
            free: () => { look = { ...fresh(randomize(look.face)), manual: true }; render({ open: true }) },
            upload: () => { toggle(false); $('[data-ps-upload]').click() },
            folder: async id => {
                const turn = ++revision
                const picked = await post('/api/app/pick_folder', draft[id] ? { initial: draft[id] } : {})
                if (!d.isConnected || turn !== revision) return
                if (!picked.ok) failed(unanswered(picked, tt('没有打开文件夹，再试一次', 'The folder was not opened. Try again')))
                else if (picked.data?.path) { draft[id] = picked.data.path; render({ focus: `[data-ps=folder][data-value="${id}"]` }) }
            },
            unlink: id => { draft[id] = ''; render({ focus: `[data-ps=folder][data-value="${id}"]` }) },
            portrait: () => toggle(pop.hidden),
            away: () => toggle(false),
        }
    }
    let act = {}
    // A page answers its own clicks. One that drew the card is over by the time it comes here.
    d.onclick = e => {
        if (busy || page !== 'card' || !d.contains(e.target)) return
        if (e.target.closest('[data-portrait]')) return act.portrait()
        if (!e.target.closest('.ps-pop')) act.away()
        if (e.target.closest('[data-create]')) return submit()
        const { ps, value } = e.target.closest('[data-ps]')?.dataset || {}
        if (ps) act[ps](value)
    }
    render()
    return d
}

// Bringing an OpenClaw or Hermes agent over, or adopting a shared one (a link, a file or a character card): its name
// and who it is come, nothing else. `back`: to where it was opened from.
export async function importDialog(app, { first = false, back } = {}) {
    const here = ((await get('/api/app/elsewhere')) || {}).found || []
    const d = dialog(`<h5>${tt('导入', 'Import')}</h5>
${here.map((f) => `<button type="button" class="opt" data-kind="${esc(f.kind)}"><b>${esc(KIND[f.kind] || f.kind)}</b><small>${esc(f.folder)}</small></button>`).join('')}
<label><span>${tt('来源', 'Source')}</span><input class="field" placeholder="${tt('分享链接、文件或角色卡', 'a share link, a file or a character card')}"></label>
<div class="row"><span class="res" role="status"></span><button type="button" class="btn quiet" ${back ? 'data-back' : 'data-cancel'}>${back ? tt('返回', 'Back') : tt('取消', 'Cancel')}</button><button type="button" class="btn" data-default>${tt('导入', 'Import')}</button></div>`, { onEscape: () => back && (back(), true) })
    let kind = here.length ? here[0].kind : null
    $$('[data-kind]', d).forEach((b, i) => { b.classList.toggle('on', i === 0); b.onclick = () => { kind = b.dataset.kind; $$('[data-kind]', d).forEach((x) => x.classList.toggle('on', x === b)) } })
    if (back) d.querySelector('[data-back]').onclick = back
    press(d.querySelector('[data-default]'), async () => {
        const source = d.querySelector('input').value.trim(), res = d.querySelector('.res')
        res.innerHTML = '<span class="spin"></span>'
        const r = source ? await post('/api/agent/take', { action: 'adopt', source }) : kind ? await post('/api/agent/take', { action: 'import', kind }) : { ok: false, error: tt('请选择一项或输入来源', 'Select an option or enter a source') }
        if (!r.ok) { res.innerHTML = `<span class="c-failed">✕ ${esc(r.error)}</span>${r.fix ? `<small class="fix">${esc(r.fix)}</small>` : ''}`; return }
        if (first) await post('/api/app/onboarded', {})
        closeDialog()
        toast(tt(`已创建 ${r.data.name}`, `Created ${r.data.name}`))
        await app.agentMade(r.data.identity)
    })
}
