// Settings › My Profile (Global): owner display name, avatar upload, and bio.
import { me as fetchMe } from '../api.js'
import { renderOwnerProfileFieldsHtml, wireOwnerProfileFields } from '../owner_profile.js'

export const identity = false

let latestMe = null

export async function draw(ctx) {
    const fresh = (await fetchMe(true)) || ctx.app?.me || {}
    latestMe = fresh
    if (fresh && fresh.participant_id && ctx.app) {
        ctx.app.me = { ...(ctx.app.me || {}), ...fresh }
    }
    return renderOwnerProfileFieldsHtml(fresh, { showSave: true, compact: false })
}

export function wire(ctx, pane) {
    wireOwnerProfileFields(pane, ctx.app, { initial: latestMe || ctx.app?.me || {} })
}
