// Updating packages one after another, so that each has its own outcome: one that fails keeps none of the others back. It goes on while the person is on another
// page; every page with packages shows the same.
import { esc, tt } from './i18n.js'
import { post } from './api.js'

let now = null // {names, at: how many are over, updated: [name], failed: [{name, error, detail}]}
const seen = new Set()

export const updating = () => (now && now.at < now.names.length ? now : null)
export const last = () => now
// `draw` is told of each step until it gives false: the page is gone.
export function watch(draw) { seen.add(draw) }
const tell = () => { for (const draw of [...seen]) if (draw(now) === false) seen.delete(draw) }

export async function updateAll(names) {
    if (updating() || !names.length) return now
    const mine = now = { names: [...names], at: 0, updated: [], failed: [] }
    tell()
    for (const name of mine.names) {
        const { ok, data, error, fix } = await post('/api/app/packages/update', { names: [name] })
        const why = !ok ? [error, fix].filter(Boolean).join(' ') : (data?.problems || []).map((one) => one.problem || one.error || String(one)).join(' · ')
        if (!ok || why) mine.failed.push({ name, why })
        else if ((data?.updated || []).length) mine.updated.push(name)
        mine.at++
        tell()
    }
    return mine
}
export function forget() { if (!updating()) now = null }

// Where it is, or what became of it; `retry`: the button that updates again those that failed.
export function updateText(one) {
    if (!one) return ''
    const { names, at, updated, failed } = one, over = at === names.length, same = at - updated.length - failed.length
    if (!over) return tt(`正在更新 ${at + 1} / ${names.length} · ${names[at]}`, `Updating ${at + 1} of ${names.length} · ${names[at]}`)
    return [updated.length ? tt(`已更新 ${updated.length} 个`, `${updated.length} updated`) : '', same ? tt(`${same} 个已是最新`, `${same} up to date`) : '',
        failed.length ? tt(`${failed.length} 个失败`, `${failed.length} failed`) : ''].filter(Boolean).join(tt('，', ', '))
}
export function updateHtml(one, retry) {
    if (!one) return ''
    const over = one.at === one.names.length
    return `<div class="pk-up${over && one.failed.length ? ' failed' : ''}" role="${over && one.failed.length ? 'alert' : 'status'}"><span>${over ? '' : '<span class="spin"></span>'}${esc(updateText(one))}</span>`
        + (over && one.failed.length ? `${retry}<ul>${one.failed.map(({ name, why }) => `<li><b>${esc(name)}</b> ${esc(why)}</li>`).join('')}</ul>` : '') + '</div>'
}
