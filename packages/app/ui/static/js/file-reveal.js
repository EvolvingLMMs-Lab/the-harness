import { post } from './api.js'
import { esc, tt } from './i18n.js'
import { ic, said } from './ui.js'

export const revealLabel = () => tt('在文件管理器中显示', 'Reveal in file manager')

export function localFileContext(app, basePath = '') {
    const cleanBase = basePath.replaceAll('\\', '/')
    const baseDir = cleanBase.includes('/') ? cleanBase.slice(0, cleanBase.lastIndexOf('/')) : ''
    return {
        ...(app.identity?.id ? { identity: app.identity.id } : {}),
        ...(app.chatScope ? app.chatScope() : (app.chat ? { chat: app.chat } : {})),
        ...(baseDir ? { base_dir: baseDir } : {}),
    }
}

async function reveal(what) {
    const result = await post('/api/app/open_path', { ...what, reveal: true })
    if (!result.ok) said(result)
}
export const revealInFileManager = async (path, context = {}) => { if (path) await reveal({ ...context, path }) }
// The file of a message: `{attachment: its id, identity}`.
export const revealAttachment = reveal

export function revealButton(path, cls = '') {
    return path ? ic('folder', revealLabel(), {
        act: 'reveal-local-path', attrs: `data-arg="${esc(path)}"`, cls,
    }) : ''
}
