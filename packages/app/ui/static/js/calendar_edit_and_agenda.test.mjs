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
