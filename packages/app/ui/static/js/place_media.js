import { sessionKey } from './api.js'

export function placeFileRawUrl(app, relPath, baseDir = '') {
    const q = new URLSearchParams()
    if (app && app.identity && app.identity.id) q.set('identity', app.identity.id)
    const scope = app.chatScope()
    if (scope.chat) q.set('chat', scope.chat)
    if (scope.workspace) q.set('workspace', scope.workspace)
    q.set('path', String(relPath || ''))
    if (baseDir) q.set('base_dir', String(baseDir))
    q.set('raw', '1')
    const tok = sessionKey()
    if (tok) q.set('token', tok)
    return `/api/app/place_file?${q.toString()}`
}

// The local pictures and videos of the messages, read through the host.
export function hydrateLocalMedia(root, app) {
    if (!root || !root.querySelectorAll || !app || !app.identity) return
    const id = app.identity.id
    const chat = app.chat
    const localMedia = [...root.querySelectorAll('[data-local-media]')]
    localMedia.forEach((el) => {
        const rawPath = el.getAttribute('data-local-media') || ''
        if (!rawPath) return
        const mediaKey = `${id}/${chat || ''}/${rawPath}`
        if (el._localMediaKey === mediaKey && el.getAttribute('src')) return
        el._localMediaKey = mediaKey
        el.setAttribute('src', placeFileRawUrl(app, rawPath))
        el.onerror = () => {
            if (!el.isConnected) return
            const btn = document.createElement('button')
            btn.type = 'button'
            btn.className = 'md-file'
            btn.dataset.act = 'open-file'
            btn.dataset.arg = rawPath
            btn.textContent = el.getAttribute('alt') || rawPath
            el.replaceWith(btn)
        }
    })
}
