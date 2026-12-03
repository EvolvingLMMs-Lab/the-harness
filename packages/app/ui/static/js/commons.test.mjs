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
