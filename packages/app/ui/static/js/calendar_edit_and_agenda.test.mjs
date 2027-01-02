import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const calJs = readFileSync(new URL('./calendar.js', import.meta.url), 'utf8')

test('calendar schedulesView respects active category filters and uses event wording', () => {
    assert.match(calJs, /function schedulesView\(body\)\s*\{\s*const planned = visible\(\)\.filter\(scheduled\)\.sort\(/)
    assert.match(calJs, /tt\('暂无日程',\s*'No upcoming events'\)/)
})

test('calendar supports double-click edit on editable events and edit/delete with undo in detail card', () => {
    assert.match(calJs, /body\.addEventListener\('dblclick',\s*\(ev\)\s*=>\s*\{[\s\S]*if \(!e \|\| !mine\(e\)\) return[\s\S]*form\(\{ \.\.\.e, edit: e \}\)/)
    assert.match(calJs, /mine\(e\) \? ic\('edit',[\s\S]*data-edit[\s\S]*ic\('trash',[\s\S]*data-delete/)
    assert.match(calJs, /const remove = \(e\) => change\(\{ action: 'remove', id: e\.id \}, tt\('已删除', 'Deleted'\), \(\) => change\(\{ action: 'restore', id: e\.id \}, tt\('已恢复', 'Restored'\)\)\)/)
})

test('calendar allows editing any specific partner directly against { identity: source } and syncs budget meter', () => {
    // Only aggregate views ('' / null) are read-only; non-active specific partners are fully editable.
    assert.match(calJs, /const readOnly = \(\) => !source/)
    assert.doesNotMatch(calJs, /const readOnly = \(\) => source !== app\.identity\.id/)
    // Writes and budget queries target `source` rather than `app.identity.id`.
    assert.match(calJs, /async function change\(body, saidText, back\)\s*\{\s*if \(readOnly\(\)\) return null\s*const identity = source/)
    assert.match(calJs, /function form\([\s\S]*?\)\s*\{\s*if \(readOnly\(\)\) return\s*const identity = source/)
    assert.match(calJs, /function selectSource\([\s\S]*?budget\(\)/)
    assert.match(calJs, /get\('\/api\/agent\/usage',\s*\{\s*identity:\s*target\s*\}\)/)
    // Open conversation routes to the event/source partner when different from app.identity.id.
    assert.match(calJs, /const targetIdentity = e\.source \|\| source \|\| app\.identity\.id/)
    assert.match(calJs, /app\.shell\.openWork\(targetIdentity,\s*e\.chat\)/)
    // No hidden .cu-head DOM-surgery hack remains.
    assert.doesNotMatch(calJs, /pageHeader\(/)
    assert.doesNotMatch(calJs, /\.cu-head \[data-act="side-toggle"\]/)
})
