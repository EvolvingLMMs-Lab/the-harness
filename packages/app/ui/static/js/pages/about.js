// Settings › Data & About (Global): version, terminal CLI status, app updates, and global
// conversation retention. Identity-specific fingerprint/folder live in Identity › Profile.
import { esc, tt } from '../i18n.js'
import { failed } from '../api.js'
import { row, problem, ic, toast } from '../ui.js'
import { icon } from '../icons.js'
import { GITHUB_REPO, GITHUB_REPO_URL, fetchStarStatus, starRepositoryOrOpen } from '../star_prompt.js'
import * as update from '../update.js'

export const identity = false

// The host says how to put it right in English; a Chinese page says what is wrong.
const wrong = (command) => tt(command.path ? '终端里的命令是另一份安装。' : '终端里找不到 the-harness。', String(command.fix || '').trim() || (command.path ? 'The terminal runs another install.' : 'the-harness was not found in PATH.'))

let looks = 0

export async function draw(ctx) {
    const [a, star] = await Promise.all([
        ctx.get('/api/app/about', { identity: ctx.app.identity.id }),
        fetchStarStatus(),
    ])
    if (!a) return problem(failed.get('/api/app/about'), { title: tt('读不到这一页', 'Failed to load this page'), retry: 'settings' })
    const fact = (label, value, more = '') => row({ title: esc(label), actions: `<span class="fv">${esc(value || '—')}</span>${more}` })
    const copy = (text) => (text ? ic('copy', tt('复制', 'Copy'), { act: 'copy-text', attrs: `data-arg="${esc(text)}"` }) : '')
    const command = a.command
    const terminal = command === undefined ? ''
        : command === null ? (looks < 4 ? fact(tt('终端命令', 'Terminal CLI'), tt('检测中…', 'Checking…')) : '')
            : fact(tt('终端命令', 'Terminal CLI'), command.path ? `${command.path}${command.version ? ` · ${command.version}` : ''}` : tt('未找到', 'Not found'), copy(command.path))
            + (command.mine === false || !command.path ? `<div class="warnline" role="alert">${esc(wrong(command))}</div>` : '')
    const starBtn = star.starred
        ? `<a class="lb" href="${esc(GITHUB_REPO_URL)}" target="_blank" rel="noopener" data-external="1">${icon('check', 14)}<span>${esc(tt('已 Star', 'Starred'))}</span></a>`
        : `<button type="button" class="lb" data-github-star>${icon('star', 14)}<span>${esc(tt('点个 Star', 'Star on GitHub'))}</span></button>`
    const githubRow = row({
        title: 'GitHub',
        sub: esc(GITHUB_REPO),
        actions: starBtn + `<a class="pg-ic" href="${esc(GITHUB_REPO_URL)}" target="_blank" rel="noopener" data-external="1" aria-label="${esc(tt('在 GitHub 打开', 'Open on GitHub'))}" data-tip="${esc(tt('在 GitHub 打开', 'Open on GitHub'))}">${icon('external', 14)}</a>`,
    })
    if (ctx.claim) ctx.claim('app.update')
    return `<div class="lg">The Harness</div>`
        + fact(tt('版本', 'Version'), a.version)
        + githubRow
        + terminal
        + await update.about(ctx.app, (name) => ctx.setting(name))
        + ctx.group(tt('数据', 'Data'), ['data.keep_days'])
        + (command === null && looks < 4 ? '<span data-looking hidden></span>' : '')
}

export function wire(ctx, pane) {
    const btn = pane.querySelector('[data-github-star]')
    if (btn) {
        btn.onclick = async () => {
            btn.disabled = true
            const res = await starRepositoryOrOpen()
            if (res.starred) {
                toast(tt('感谢支持', 'Thanks for the star'))
                ctx.reload()
            } else {
                btn.disabled = false
            }
        }
    }
    if (!pane.querySelector('[data-looking]')) return
    looks++
    setTimeout(() => { if (ctx.app.section === 'about') ctx.reload() }, 2500)
}
