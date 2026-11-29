// Settings › Channels & Sources (Identity): chat channel accounts and skill sources.
import * as connectors from './connectors.js'

export const identity = true

export async function draw(ctx) {
    return connectors.draw(ctx, { only: 'identity' })
}

export function actions() {
    // Connector actions are registered once via integrations.js; no duplicate listeners.
}
