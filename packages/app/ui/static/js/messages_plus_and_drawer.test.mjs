import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const STATIC = path.resolve(HERE, '..')
const read = (rel) => fs.readFileSync(path.join(STATIC, rel), 'utf8')

test('Messages + button opens dual New partner / New group menu gated by permissions', () => {
    const talkJs = read('js/talk.js')
    assert.match(talkJs, /btn\('create', 'plus', tt\('新建', 'New'\)\)/)
    assert.match(talkJs, /const allowed = canCreatePartner\(\) \|\| canCreateGroup\(app\)/)
    assert.match(talkJs, /case 'create':\s*\{[\s\S]*tt\('新建伙伴', 'New partner'\)[\s\S]*app\.newIdentity\?\.\(\)[\s\S]*tt\('发起群聊', 'New group'\)[\s\S]*newGroup\(\)/)
})

test('Messages detail drawer deduplicates Workspace label and docks side-by-side on desktop viewports', () => {
    const talkJs = read('js/talk.js')
    const historyJs = read('js/talk_history.js')
    const talkCss = read('talk.css')

    assert.match(talkJs, /\['task_ref', 'plan', tt\('工作卡片', 'Work cards'\)\]/)
    assert.match(historyJs, /\['task_ref', '工作卡片', 'Work cards'/)
    assert.match(talkCss, /@media \(min-width:900px\)\s*\{[\s\S]*\.tk-drawer\s*\{[^}]*position:static;[^}]*flex:none;[^}]*width:268px/)
})
