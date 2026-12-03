import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'

globalThis.location = { search: '' }
const { renderAvatarHtml, resolveGhostColors } = await import('./avatars.js')

const __dirname = dirname(fileURLToPath(import.meta.url))

describe('Commons avatar identity resolution', () => {
    it('commons.js resolves sender identity from app.identities and passes { size: 24 }', () => {
        const src = readFileSync(join(__dirname, 'commons.js'), 'utf8')
        assert.match(src, /renderAvatarHtml\(resolveSenderIdentity\(app,\s*m\.sender,\s*m\.name\),\s*\{\s*size:\s*24\s*\}\)/)
        assert.ok(!src.includes('renderAvatarHtml({ id: m.sender, name: m.name }, 24)'))
        assert.match(src, /avatarKey/)
    })

    it('uses configured identity avatar_preset color and exact 24px size instead of default id hash', () => {
        const fableIdent = { id: 'fable', name: 'fable', avatar_preset: 'ghost-peach', has_avatar: false }
        const fallbackHtml = renderAvatarHtml({ id: 'fable', name: 'fable' }, { size: 24 })
        const configuredHtml = renderAvatarHtml(fableIdent, { size: 24 })

        const peachColor = resolveGhostColors('ghost-peach').body
        assert.ok(configuredHtml.includes(`fill="${peachColor}"`))
        assert.ok(configuredHtml.includes('width="24" height="24"'))
        assert.notEqual(configuredHtml, fallbackHtml)
    })
})

describe('Commons room history virtual seq handling', () => {
    it('chat.js renders synthesized negative-seq commons.message records alongside persisted records', async () => {
        const { deriveFeedModel } = await import('./chat.js')
        const records = [
            {
                seq: -2, event: 'event', kind: 'commons.message', place: 'commons', time: 100, commons_history: true,
                data: { room: 'lounge', id: 'm1', sender: 'neon', name: 'Neon', text: 'Earlier message 1' },
            },
            {
                seq: -1, event: 'event', kind: 'commons.message', place: 'commons', time: 110, commons_history: true,
                data: { room: 'lounge', id: 'm2', sender: 'fable', name: 'Fable', text: 'Earlier message 2' },
            },
            {
                seq: 1, event: 'event', kind: 'commons.message', place: 'commons', time: 120, own: true,
                data: { room: 'lounge', id: 'm3', sender: 'deepseek', name: 'deepseek', text: 'New agent reply' },
            },
        ]
        const model = deriveFeedModel(records, {})
        const joined = model.html.join('\n')
        const i1 = joined.indexOf('Earlier message 1')
        const i2 = joined.indexOf('Earlier message 2')
        const i3 = joined.indexOf('New agent reply')
        assert.ok(i1 >= 0 && i2 > i1 && i3 > i2, 'expected chronological rendering of synthesized and persisted messages')
    })

    it('app.js accepts synthesized seq<=0 rows on initial after=0 snapshot without advancing lastSeq below real max', () => {
        const src = readFileSync(join(__dirname, 'app.js'), 'utf8')
        assert.match(src, /if\s*\(lastSeq === 0 && !fromStream\)/)
        assert.match(src, /fresh\.reduce\(\(m,\s*r\)\s*=>\s*\(typeof r\.seq === 'number' && r\.seq > m \? r\.seq : m\),\s*0\)/)
    })
})

describe('Spaces UI unification and sidebar dedup contracts', () => {
    it('app.css places .cm-body in the unified rounded stage and uses only valid --ar-* tokens', () => {
        const css = readFileSync(join(__dirname, '..', 'app.css'), 'utf8')
        assert.match(css, /\.cu-body,\s*\.cm-body\s*\{/)
        for (const badToken of ['--ar-border', '--ar-card', '--ar-hover', '--ar-active']) {
            assert.ok(!css.includes(badToken), `app.css must not reference undefined token ${badToken}`)
        }
    })

    it('sidebar.js hides duplicate place-commons rows when not actively opened', async () => {
        const { isHiddenPlaceShell } = await import('./sidebar.js')
        assert.equal(isHiddenPlaceShell({ kind: 'place', place: 'commons', chat: 'place-commons-room-lounge' }, { currentChat: 'main' }), true)
        assert.equal(isHiddenPlaceShell({ kind: 'place', place: 'commons', chat: 'place-commons' }, { currentChat: 'main' }), true)
        assert.equal(isHiddenPlaceShell({ kind: 'place', place: 'commons', chat: 'place-commons-room-lounge' }, { currentChat: 'place-commons-room-lounge' }), false)
    })
})
