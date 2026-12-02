// Settings › Integrations (Global): MCP servers, external agents (ACP), and packages.
import * as connectors from './connectors.js'
import * as packages from './packages.js'

export const identity = false

export async function draw(ctx) {
    const [connHtml, pkgHtml] = await Promise.all([
        connectors.draw(ctx, { only: 'global' }),
        packages.draw(ctx),
    ])
    return connHtml + pkgHtml
}

export function wire(ctx, pane) {
    connectors.wire(ctx, pane)
    if (packages.wire) packages.wire(ctx, pane)
}

export function actions(app) {
    connectors.actions(app)
    packages.actions(app)
}
