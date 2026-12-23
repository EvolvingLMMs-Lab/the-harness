import { get } from './api.js'
import { esc, tt } from './i18n.js'
import { dialog, closeDialog } from './ui.js'
import { icon } from './icons.js'
import { previewQuery, sourceLabel } from './shared_preview_logic.js'

export function sharedCard(kind, row, action) {
    if (!previewQuery(kind, row)) return ''
    const label = sourceLabel(row.source_ref) || tt('共享文件', 'Shared file')
    return `<button type="button" class="shared-card" ${action ? `data-act="${esc(action)}"` : 'data-tk="preview"'}>
        ${icon('file', 16)}<span>${esc(label)}</span><small>${tt('预览', 'Preview')}</small>${icon('right', 12)}</button>`
}

export async function showSharedPreview(kind, row) {
    const query = previewQuery(kind, row)
    if (!query) return
    const abort = new AbortController()
    const d = dialog(`<h5>${tt('共享文件', 'Shared file')}</h5>
        <div class="shared-excerpt" role="status">${tt('正在加载…', 'Loading…')}</div>
        <div class="row"><span class="res">${tt('只读', 'Read only')}</span>
        <button type="button" class="btn quiet" data-default data-dismiss>${tt('关闭', 'Close')}</button></div>`,
        { onClose: () => abort.abort() })
    d.querySelector('[data-dismiss]').onclick = closeDialog
    const answer = await get('/api/app/artifact-preview', query, { signal: abort.signal })
    if (!d.isConnected || abort.signal.aborted) return
    const body = d.querySelector('.shared-excerpt')
    if (!answer?.ok || answer.source_kind !== kind || answer.source_id !== query[kind + '_id']) {
        body.textContent = answer?.available === false ? tt('预览服务未连接', 'Preview service unavailable')
            : tt('无法预览此文件', 'Preview unavailable')
        return
    }
    // Never navigate to the file or load screenshot_uri, even for an authorized share.
    const title = sourceLabel(answer)
    if (title) d.querySelector('h5').textContent = title
    body.textContent = answer.text_excerpt || tt('暂无文字摘要', 'No text preview')
}
