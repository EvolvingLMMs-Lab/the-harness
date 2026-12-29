// The card by which an agent is made: what is sent of it, and that no other page makes one or has a look, a field or an id of its own for it.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'

globalThis.location ??= { search: '' }
globalThis.navigator ??= { language: 'en' }
const { language } = await import('./i18n.js')
const { chosen, newAgentSteps, ownWords, wrong } = await import('./new_agent.js')
const { initialFace, wornBy } = await import('./partner_recipe.js')

const here = new URL('.', import.meta.url)
const pages = readdirSync(here, { recursive: true }).map(String).filter(name => name.endsWith('.js'))
const read = name => readFileSync(new URL(name.replaceAll('\\', '/'), here), 'utf8')
const fields = [
    { id: 'name', kind: 'text' }, { id: 'avatar', kind: 'avatar' }, { id: 'model', kind: 'model' }, { id: 'text', kind: 'persona' },
    { id: 'workspace', kind: 'folder' }, { id: 'id', kind: 'id' }, { id: 'limit', kind: 'money' }, { id: 'later', kind: 'text' },
]

test('what was chosen is sent under the names of the fields, and the look as what is worn', () => {
    const face = initialFace('claude', 'abcd')
    const draft = { name: ' Nova ', avatar: '', model: 'm1', text: 'Dry.\n', workspace: '', id: '', limit: '7', later: 'x' }
    assert.deepEqual(chosen(fields, draft, { face }), { action: 'new', lang: language(), name: 'Nova', model: 'm1', text: 'Dry.', limit: 7, later: 'x', accessories: wornBy(face) })
})

test('what cannot be is said while it is typed', () => {
    const agents = [{ id: 'nova', name: '小薇' }]
    const at = draft => wrong(fields, draft, agents)?.[0]
    assert.equal(at({ name: ' 小薇 ' }), 'name')
    assert.equal(at({ name: 'Other', id: 'no id' }), 'id')
    assert.equal(at({ name: 'Other', id: 'Nova' }), 'id')
    assert.equal(at({ name: 'Other', limit: '5000' }), 'limit')
    assert.equal(at({ name: 'Other', id: 'other', limit: '7' }), undefined)
    assert.equal(at({ name: '', id: '', limit: '' }), undefined)
})

test('another draft takes the place of the one before and not of what was typed', () => {
    assert.equal(ownWords('Mine.', ''), 'Mine.')
    assert.equal(ownWords('You are Nova.', 'You are Nova.'), '')
    assert.equal(ownWords('You are Nova.\n\nMine.', 'You are Nova.'), 'Mine.')
    assert.equal(ownWords('You are Nova, changed.', 'You are Nova.'), 'You are Nova, changed.')
})

test('an agent is made in one place, and the model is chosen before it', () => {
    const making = pages.filter(name => /action: ?'(new|setup)'/.test(read(name)) && /agent\/identity|chosen\(/.test(read(name)))
    assert.deepEqual(making, ['new_agent.js'])
    for (const name of ['app.js', 'onboarding.js']) assert.match(read(name), /newAgent\(app/)
    assert.deepEqual(newAgentSteps({ title: { zh: 'Partner', en: 'Partner' }, fields: [{ id: 'm', kind: 'model', label: { zh: 'Mind', en: 'Mind' } }] }), ['Mind', 'Partner'])
    for (const name of pages) assert.doesNotMatch(read(name), /birthFace|bot_wizard/, name)
})
