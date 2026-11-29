// Settings › General (Global): appearance, language, chat preferences, notifications,
// startup, web search, terminal editor, and global instruction-file discovery.
import { tt } from '../i18n.js'
import { toggle, flash } from '../ui.js'
import { prefs } from '../prefs.js'

export const identity = false

export async function draw(ctx) {
    return ``
        + `<div class="lg">${tt('外观', 'Appearance')}</div>`
        + ctx.setting('general.language')
        + ctx.setting('general.theme')
        + `<div class="lg">${tt('对话', 'Chat')}</div>`
        + `<div class="sr" data-thinking><div><b id="sr-thinking">${tt('显示思考内容', 'Show thinking')}</b></div><div class="ctl">${toggle(prefs.get('thinking.show', true), tt('显示思考内容', 'Show thinking'))}</div></div>`
        + ctx.setting('search.provider')
        + `<div class="lg">${tt('通知与启动', 'Notifications & Startup')}</div>`
        + ctx.setting('general.notifications')
        + ctx.setting('agent.autostart')
        + ctx.setting('general.open_browser')
        + ctx.group(tt('终端对话', 'Terminal chat'), ['terminal.editor_mode'])
        + ctx.group(tt('指令文件', 'Instruction files'), ['instructions.load', 'instructions.files', 'instructions.root_markers', 'instructions.max_bytes', 'instructions.exclude'])
}

export function wire(ctx, pane) {
    const think = pane.querySelector('[data-thinking] .tog')
    if (!think) return
    think.onclick = () => {
        const shown = !think.classList.contains('on')
        think.classList.toggle('on', shown); think.setAttribute('aria-checked', shown ? 'true' : 'false')
        ctx.app.showThinking(shown)
        flash(think.parentElement, tt('已保存', 'Saved'))
    }
}
