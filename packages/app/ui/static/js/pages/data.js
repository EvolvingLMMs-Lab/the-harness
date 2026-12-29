// Settings › Data, after Hermes Desktop's profile export and import and ChatGPT's data
// controls: each thing that can be done with an identity's data is a line with its button. Sharing shows everything that becomes public before it is sent; a backup
// is encrypted with a passphrase and restored from a file picked here; retiring and deleting
// say what goes and ask first.
import { esc, tt, word, usd } from '../i18n.js'
import { post, get } from '../api.js'
import { $$, on, dialog, closeDialog, press, toast, row, mark, lock, selectTriggerHtml, wireSelect } from '../ui.js'
import { importDialog } from '../new_agent.js'

let c = null

const line = (title, sub, label, action, danger = false) => row({ title: esc(title), sub: esc(sub), actions: `<button type="button" class="lb${danger ? ' danger' : ''}" data-act="${action}">${esc(label)}</button>` })
const failedIn = (d, r) => { d.querySelector('.res').innerHTML = `<span class="c-failed">✕ ${esc(r.error || tt('操作失败', 'Action failed'))}</span>${r.fix ? `<small class="fix">${esc(r.fix)}</small>` : ''}` }
const buttons = (yes, danger = false) => `<div class="row"><span class="res" role="status"></span><button type="button" class="btn quiet" data-no${danger ? ' autofocus' : ''}>${tt('取消', 'Cancel')}</button><button type="button" class="btn${danger ? ' danger' : ''}" data-default>${esc(yes)}</button></div>`

export function isIdentityRetired(ctx) {
    const entry = ((ctx && ctx.app && ctx.app.identities) || []).find((i) => i.id === ctx.id)
    return !!(entry && entry.moved)
}

export function drawRetiredNotice(ctx) {
    if (!isIdentityRetired(ctx)) return ''
    return row({
        title: esc(tt('已在这台电脑上停用', 'Retired on this computer')),
        sub: esc(tt('数据还在这台电脑上', 'Its data is still on this computer')),
        marks: mark(tt('已停用', 'off'), 'off'),
        actions: `<button type="button" class="lb" data-act="data-unretire">${esc(tt('重新启用', 'Re-enable'))}</button>`,
    })
}

// The working copies that conversations of earlier versions had.
export function worktreesHtml(worktrees) {
    if (!worktrees.length) return ''
    return `<div class="lg">${tt('工作副本', 'Worktrees')}<small>${worktrees.length}</small></div>`
        + worktrees.map((one) => row({ title: esc(one.name), sub: esc(one.path), actions: `<button type="button" class="lb" data-act="open-local-path" data-arg="${esc(one.path)}">${tt('打开', 'Open')}</button>` })).join('')
}

export async function drawIdentityActions(ctx) {
    c = ctx
    const retired = isIdentityRetired(ctx)
    const [history, copies] = await Promise.all([get('/api/sessions/import').catch(() => null), get('/api/agent/worktrees', { identity: ctx.id })])
    const historyInfo = history || {}, worktrees = (copies && copies.worktrees) || []
    const historyProviders = Array.isArray(historyInfo.providers) ? historyInfo.providers : []
    const historySub = historyProviders.map((p) => tt(p.name_zh || p.name || p.id, p.name || p.id)).join(tt('、', ', '))
    return ``
        + `<div class="lg">${tt('导出与备份', 'Export & Backup')}</div>`
        + line(tt('分享', 'Share'), '', tt('分享…', 'Share…'), 'data-share')
        + line(tt('角色卡', 'Character card'), '', tt('导出…', 'Export…'), 'data-card')
        + line(tt('备份', 'Back up'), tt('口令加密', 'Encrypted with passphrase'), tt('备份…', 'Back up…'), 'data-backup')
        + line(tt('恢复', 'Restore'), '', tt('恢复…', 'Restore…'), 'data-restore')
        + line(tt('导入', 'Import'), tt('OpenClaw、Hermes 或分享包', 'OpenClaw, Hermes, or shared package'), tt('导入…', 'Import…'), 'data-import')
        + line(tt('聊天记录', 'Chat history'), historySub, tt('导入…', 'Import…'), 'data-import-history')
        + worktreesHtml(worktrees)
        + `<div class="lg">${tt('停用与删除', 'Retire & Delete')}</div>`
        + (retired
            ? drawRetiredNotice(ctx)
            : line(tt('在这台电脑上停用', 'Retire on this computer'), tt('数据留着', 'Its data stays'), tt('停用…', 'Retire…'), 'data-retire', true))
        + line(tt('删除伙伴', 'Delete agent'), tt('不可恢复', 'Cannot be undone'), tt('删除…', 'Delete…'), 'data-delete', true)
}

// Where a file goes: its path, and a button that picks the folder.
const joined = (folder, name) => (folder ? `${folder.replace(/[\\/]+$/, '')}${folder.includes('\\') ? '\\' : '/'}${name}` : name)
const pathField = (value) => `<div class="path"><span>${tt('存到', 'Save to')}</span><input class="field" data-path spellcheck="false" aria-label="${tt('存到', 'Save to')}" value="${esc(value)}"><button type="button" class="btn quiet" data-folder>${tt('选文件夹…', 'Choose folder…')}</button></div>`
async function saveTo(name) { return joined(((await get('/api/app/about', { identity: c.id })) || {}).save_to, name) }
function wireFolder(d) {
    const input = d.querySelector('[data-path]'), button = d.querySelector('[data-folder]')
    button.onclick = () => lock(button, (async () => {
        const at = Math.max(input.value.lastIndexOf('/'), input.value.lastIndexOf('\\'))
        const r = await post('/api/app/pick_folder', { initial: input.value.slice(0, Math.max(at, 0)), title: tt('存到', 'Save to') })
        if (!r.ok || r.data.supported === false) return failedIn(d, r.ok ? { error: tt('这台电脑上打不开文件夹窗口，请直接填路径。', 'No folder window can be opened here. Type the path.') } : r)
        if (r.data.path) input.value = joined(r.data.path, input.value.slice(at + 1))
    })())
}

function share() {
    const d = dialog(`<h5>${tt('分享', 'Share')} ${esc(c.name)}</h5><div class="pv"><b>${tt('将公开的内容', 'What becomes public')}</b><div data-preview><span class="spin"></span></div></div>

<label><span>${tt('发到', 'Send to')}</span><input class="field" data-to spellcheck="false" placeholder="github:you/${esc(c.id)}-agent"></label>` + buttons(tt('分享', 'Share')))
    d.classList.add('wide')
    const preview = async () => {
        const box = d.querySelector('[data-preview]')
        box.innerHTML = '<span class="spin"></span>'
        const r = await post('/api/agent/take', { identity: c.id, action: 'share', preview: true })
        if (!d.isConnected) return
        if (!r.ok) { box.innerHTML = `<span class="c-failed">✕ ${esc(r.error)}</span>`; return }
        const p = r.data || {}
        box.innerHTML = [[tt('文字', 'Texts'), (p.texts || []).map((t) => String(t.file || '').split('/').slice(2).join('/') || t.file)], [tt('其他文件', 'Other files'), (p.other_files || []).map((f) => String(f).split('/').slice(2).join('/'))], [tt('仅保留本地（不导出）', 'Kept locally (excluded)'), (p.left_out || []).map((one) => word('kept here', one))]]
            .filter(([, list]) => list.length).map(([name, list]) => `<div><i>${esc(name)}</i> ${list.map(esc).join(' · ')}</div>`).join('')
    }
    preview()
    d.querySelector('[data-no]').onclick = closeDialog
    press(d.querySelector('[data-default]'), async () => {
        const to = d.querySelector('[data-to]').value.trim()
        if (!to) { failedIn(d, { error: tt('先填发到哪里。', 'Say where to send it first.'), fix: tt('一个 GitHub 仓库（github:你/名字）或者一个文件夹。', 'A GitHub repository (github:you/name) or a folder.') }); return }
        const r = await post('/api/agent/take', { identity: c.id, action: 'share', to })
        if (!r.ok) return failedIn(d, r)
        d.querySelector('.res').innerHTML = `<span class="c-done">✓ ${esc(r.data.sent || r.data.link || tt('已发出', 'sent'))}</span>`
    })
}

async function card() {
    const d = dialog(`<h5>${tt('导出角色卡', 'Export a character card')}</h5><label><span>${tt('格式', 'Format')}</span>${selectTriggerHtml({ cls: 'field', value: 'json', label: 'JSON', attrs: 'data-kind' })}</label>
${pathField(await saveTo(`${c.id}.card.json`))}` + buttons(tt('导出', 'Export')))
    d.querySelector('[data-no]').onclick = closeDialog
    wireFolder(d)
    const path = d.querySelector('[data-path]')
    wireSelect(d.querySelector('[data-kind]'), { options: ['json', 'png'].map((value) => ({ value, label: value.toUpperCase() })), value: 'json',
        onChange: (value) => { path.value = path.value.replace(/(\.(json|png))?$/i, `.${value}`) } })
    press(d.querySelector('[data-default]'), async () => {
        const r = await post('/api/agent/take', { identity: c.id, action: 'card', path: d.querySelector('[data-path]').value })
        if (!r.ok) return failedIn(d, r)
        closeDialog(); toast(tt(`已导出到 ${r.data.sent || r.data.path || ''}`, `Exported to ${r.data.sent || r.data.path || ''}`))
    })
}

async function backup() {
    const d = dialog(`<h5>${tt('备份', 'Back up')} ${esc(c.name)}</h5><p class="note warn">${tt('口令丢了就恢复不了。', 'Without the passphrase it cannot be restored.')}</p>
<label><span>${tt('口令', 'Passphrase')}</span><input class="field" data-pass type="password" autocomplete="new-password"></label>
<label><span>${tt('再输一次', 'Once more')}</span><input class="field" data-again type="password" autocomplete="new-password"></label>
${pathField(await saveTo(`${c.id}.harness-backup`))}
<label class="check"><input type="checkbox" data-keys><span>${tt('带上模型的密钥', 'Include the model keys')}</span></label>` + buttons(tt('备份', 'Back up')))
    d.querySelector('[data-no]').onclick = closeDialog
    wireFolder(d)
    press(d.querySelector('[data-default]'), async () => {
        const pass = d.querySelector('[data-pass]').value
        if (!pass) return failedIn(d, { error: tt('先填口令。', 'Give a passphrase first.') })
        if (pass !== d.querySelector('[data-again]').value) return failedIn(d, { error: tt('两次输入的口令不一样。', 'The two passphrases differ.') })
        const r = await post('/api/agent/take', { identity: c.id, action: 'backup', path: d.querySelector('[data-path]').value, passphrase: pass, with_keys: d.querySelector('[data-keys]').checked })
        if (!r.ok) return failedIn(d, r)
        closeDialog(); toast(tt('已备份。在新电脑上恢复后要重新登录渠道。', 'Backed up. After restoring on the new computer, log in to channels again.'))
    })
}

// Restore from a file picked here: its bytes go to the host with the passphrase. The host
// checks the passphrase before it touches anything; an identity of the same id that is
// already here is replaced only after the owner says so (the one that was here is kept aside).
function restore() {
    const d = dialog(`<h5>${tt('恢复', 'Restore')}</h5>
<label><span>${tt('备份文件', 'Backup file')}</span><input class="field" data-file type="file" accept=".harness-backup,application/octet-stream"></label>
<label><span>${tt('口令', 'Passphrase')}</span><input class="field" data-pass type="password" autocomplete="off"></label>` + buttons(tt('恢复', 'Restore')))
    const main = d.querySelector('[data-default]'), picked = d.querySelector('[data-file]'), phrase = d.querySelector('[data-pass]')
    let replace = false
    const again = () => { replace = false; main.textContent = tt('恢复', 'Restore'); main.classList.remove('danger') }
    picked.onchange = again; phrase.oninput = again
    d.querySelector('[data-no]').onclick = closeDialog
    press(main, async () => {
        const file = picked.files[0], pass = phrase.value
        if (!file) return failedIn(d, { error: tt('先选备份文件。', 'Pick the backup file first.') })
        if (!pass) return failedIn(d, { error: tt('先填口令。', 'Give the passphrase first.') })
        d.querySelector('.res').innerHTML = `<span class="spin"></span>${tt('正在恢复…', 'restoring…')}`
        const data = await new Promise((done, fail) => { const reader = new FileReader(); reader.onload = () => done(String(reader.result).split(',')[1] || ''); reader.onerror = () => fail(reader.error); reader.readAsDataURL(file) }).catch(() => null)
        if (data === null) return failedIn(d, { error: tt('无法读取该文件。', 'Could not read this file.') })
        const r = await post('/api/agent/take', { action: 'restore', name: file.name, data, passphrase: pass, replace })
        if (!r.ok) {
            failedIn(d, r)
            if (r.code === 'identity_exists') { replace = true; main.textContent = tt('替换这里的那个', 'Replace the one here'); main.classList.add('danger') } // pressing again says yes
            else if (r.code === 'backup_passphrase') { phrase.focus(); phrase.select() }
            else if (r.code === 'not_backup' || r.code === 'backup_data') picked.focus()
            return
        }
        const got = r.data || {}, name = got.name || got.identity || ''
        closeDialog()
        toast(tt(`已恢复“${name}”。`, `Restored "${name}".`) + ((got.channels || []).length ? ' ' + tt(`这些渠道账号要重新登录：${got.channels.join('、')}`, `Log in again to: ${got.channels.join(', ')}`) : ''))
        await c.app.reloadIdentities(); c.reload()
    })
}

function retire() {
    const retiredId = c.id
    const d = dialog(`<h5>${tt('停用', 'Retire')} ${esc(c.name)}</h5><p class="note warn">${tt('它在这台电脑上停下，数据留着。', 'It stops on this computer; its data stays.')}</p>` + buttons(tt('停用', 'Retire'), true))
    d.querySelector('[data-no]').onclick = closeDialog
    press(d.querySelector('[data-default]'), async () => {
        const r = await post('/api/agent/take', { identity: retiredId, action: 'retire' })
        if (!r.ok) return failedIn(d, r)
        closeDialog(); toast(tt('已停用', 'Retired'))
        if (c.app.afterRetire) await c.app.afterRetire(retiredId)
        else { await c.app.reloadIdentities(); c.reload(); c.app.refresh() }
    })
}

function unretire(btn) {
    if (!c) return
    const id = c.id
    const run = post('/api/agent/take', { identity: id, action: 'unretire' }).then(async (r) => {
        if (!r.ok) { toast(r.error || tt('重新启用失败', 'Failed to re-enable')); return }
        toast(tt('已重新启用', 'Re-enabled'))
        if (c.app.afterUnretire) await c.app.afterUnretire(id)
        else { await c.app.reloadIdentities(); await c.reload(); c.app.refresh() }
    })
    return btn ? lock(btn, run) : run
}

// Deleting says what goes with it first: its chats, its channels and what it spent.
async function remove() {
    const d = dialog(`<h5>${tt('删除', 'Delete')} ${esc(c.name)}</h5><div data-goes><span class="spin"></span>${tt('正在统计数据…', 'Calculating data…')}</div>
<p class="note warn">${tt('它的记忆和私钥会一起永久删除，不能恢复。', 'Its memory and private keys are permanently deleted and cannot be restored.')}</p>
<label><span>${tt('输入它的 id 确认', 'Type its id to confirm')}</span><input class="field" data-confirm spellcheck="false" placeholder="${esc(c.id)}"></label>` + buttons(tt('删除', 'Delete'), true))
    d.querySelector('[data-no]').onclick = closeDialog
    const [chats, channels, usage] = await Promise.all([get('/api/agent/chats', { identity: c.id }), get('/api/agent/channels', { identity: c.id }), get('/api/agent/usage', { identity: c.id, range: 'month' })])
    if (!d.isConnected) return
    const n = ((chats && chats.chats) || []).length, accounts = ((channels && channels.channels) || [])
    const showCost = !usage || (usage.budget_available !== false && (usage.today || {}).budget_available !== false) || Number(usage.cost_usd) > 0
    d.querySelector('[data-goes]').innerHTML = `<ul class="goes"><li>${tt(`${n} 个对话和它们的记录`, `${n} chat${n === 1 ? '' : 's'} and their records`)}</li>`
        + `<li>${accounts.length ? tt(`${accounts.length} 个渠道账号：`, `${accounts.length} channel account${accounts.length === 1 ? '' : 's'}: `) + accounts.map((a) => esc(a.title || a.account)).join(tt('、', ', ')) : tt('没有渠道账号', 'no channel accounts')}</li>`
        + (showCost ? `<li>${tt(`最近 30 天花了 ${usd((usage || {}).cost_usd)}（记录一起删）`, `${usd((usage || {}).cost_usd)} spent in the last 30 days (the record goes too)`)}</li>` : '')
        + `</ul>`
    press(d.querySelector('[data-default]'), async () => {
        if (d.querySelector('[data-confirm]').value.trim() !== c.id) return failedIn(d, { error: tt(`输入 ${c.id} 才能删除。`, `Type ${c.id} to delete it.`) })
        const r = await post('/api/agent/identity', { action: 'delete', id: c.id })
        if (!r.ok) return failedIn(d, r)
        closeDialog(); toast(tt(`已删除 ${c.id}`, `Deleted ${c.id}`))
        await c.app.identityGone(c.id)
    })
}

async function importHistory(app) {
    const info = (await get('/api/sessions/import').catch(() => null)) || {}
    const providers = Array.isArray(info.providers) ? info.providers : []
    let selected = providers.length ? providers[0] : null
    const placeholderFor = (p) => {
        if (!p) return '*.jsonl'
        const ext = (p.extensions && p.extensions[0]) || '.jsonl'
        return p.default_root ? `~/${p.default_root}/…${ext}` : `*${ext}`
    }
    const d = dialog(`<h5>${tt('导入聊天记录', 'Import chat history')}</h5>
<div data-providers>${providers.map((p, i) => `<button type="button" class="opt${i === 0 ? ' on' : ''}" data-provider="${esc(p.id)}"><b>${esc(tt(p.name_zh || p.name || p.id, p.name || p.id))}</b>${p.default_root ? `<small>~/${esc(p.default_root)}</small>` : ''}</button>`).join('')}</div>
<div class="path"><span>${tt('记录文件', 'Transcript file')}</span><input class="field" data-file spellcheck="false" aria-label="${tt('记录文件', 'Transcript file')}" placeholder="${esc(placeholderFor(selected))}"><button type="button" class="btn quiet" data-pick>${tt('选文件…', 'Choose file…')}</button></div>` + buttons(tt('导入', 'Import')))
    const fileInput = d.querySelector('[data-file]')
    const pickBtn = d.querySelector('[data-pick]')
    $$('[data-provider]', d).forEach((btn) => {
        btn.onclick = () => {
            selected = providers.find((p) => p.id === btn.dataset.provider) || selected
            $$('[data-provider]', d).forEach((other) => other.classList.toggle('on', other === btn))
            fileInput.placeholder = placeholderFor(selected)
        }
    })
    if (pickBtn) {
        pickBtn.onclick = async () => {
            const init = fileInput.value.trim() || (selected && selected.default_root ? `~/${selected.default_root}` : '')
            const picked = await post('/api/app/pick_file', {
                initial: init,
                title: tt('选择聊天记录文件', 'Select transcript file'),
                extensions: (selected && selected.extensions) || ['.jsonl'],
            })
            if (picked.ok && picked.data && picked.data.path) {
                fileInput.value = picked.data.path
            }
        }
    }
    d.querySelector('[data-no]').onclick = closeDialog
    press(d.querySelector('[data-default]'), async () => {
        const file = fileInput.value.trim()
        if (!selected) return failedIn(d, { error: tt('没有可用的导入格式。', 'No import providers available.') })
        if (!file) return failedIn(d, { error: tt('请先选择记录文件。', 'Select a transcript file first.') })
        d.querySelector('.res').innerHTML = `<span class="spin"></span>${tt('正在导入…', 'importing…')}`
        const r = await post('/api/sessions/import', { provider: selected.id, file, follow: false })
        if (!r.ok) return failedIn(d, r)
        const got = r.data || {}
        const label = got.id || got.run || ''
        closeDialog()
        toast(got.duplicate
            ? tt(`已存在会话 ${label}`, `Already imported ${label}`)
            : tt(`已导入会话 ${label}`, `Imported ${label}`))
        if (app && app.refresh) app.refresh()
    })
}

export function actions(app) {
    on('data-share', share)
    on('data-card', card)
    on('data-backup', backup)
    on('data-restore', restore)
    on('data-import', () => importDialog(app))
    on('data-import-history', () => importHistory(app))
    on('data-retire', retire)
    on('data-unretire', (n) => unretire(n))
    on('data-delete', remove)
}
