// Settings › Data & About (Global): version, terminal CLI status, app updates, and global
// conversation retention. Identity-specific fingerprint/folder live in Identity › Profile.
import { esc, tt } from '../i18n.js'
import { failed } from '../api.js'
import { row, problem, ic } from '../ui.js'
import { icon } from '../icons.js'
import { GITHUB_REPO, GITHUB_REPO_URL, isStarred, star, starDoes } from '../star_prompt.js'
import * as update from '../update.js'

export const identity = false

// What is wrong with the command of a terminal, and what to do about it.
export function wrong({ path, own }) {
    const folder = own ? own.replace(/[\\/][^\\/]*$/, '') : ''
    if (!folder) return tt('这份安装没有自己的终端命令，用 python -m harness 运行', 'This install has no command of its own: run python -m harness')
    return path ? tt(`终端里的命令是另一份安装。卸载那一份，或者把 ${folder} 放到 PATH 最前面，再开一个终端`, `The terminal runs another install. Uninstall that one, or put ${folder} first in PATH, then open a new terminal`)
        : tt(`终端里找不到 the-harness。把 ${folder} 加到 PATH，再开一个终端`, `the-harness is not in PATH. Add ${folder} to it, then open a new terminal`)
}

let looks = 0

export async function draw(ctx) {
    const a = await ctx.get('/api/app/about', { identity: ctx.app.identity.id })
    if (!a) return problem(failed.get('/api/app/about'), { title: tt('读不到这一页', 'Failed to load this page'), retry: 'settings' })
    const fact = (label, value, more = '') => row({ title: esc(label), actions: `<span class="fv">${esc(value || '—')}</span>${more}` })
    const copy = (text) => (text ? ic('copy', tt('复制', 'Copy'), { act: 'copy-text', attrs: `data-arg="${esc(text)}"` }) : '')
    const command = a.command
    const terminal = command === undefined ? ''
        : command === null ? (looks < 4 ? fact(tt('终端命令', 'Terminal CLI'), tt('检测中…', 'Checking…')) : '')
            : fact(tt('终端命令', 'Terminal CLI'), command.path ? `${command.path}${command.version ? ` · ${command.version}` : ''}` : tt('未找到', 'Not found'), copy(command.path))
            + (command.mine === false || !command.path ? `<div class="warnline" role="alert">${esc(wrong(command))}</div>` : '')
    const starBtn = isStarred()
        ? `<a class="lb" href="${esc(GITHUB_REPO_URL)}" target="_blank" rel="noopener" data-external="1">${icon('check', 14)}<span>${tt('已点 Star', 'Starred')}</span></a>`
        : `<button type="button" class="lb" data-github-star data-tip="${esc(starDoes())}">${icon('star', 14)}<span>${tt('点 Star', 'Star')}</span></button>`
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
            if (await star()) return ctx.reload()
            btn.disabled = false
        }
    }
    if (!pane.querySelector('[data-looking]')) return
    looks++
    setTimeout(() => { if (ctx.app.section === 'about') ctx.reload() }, 2500)
}
