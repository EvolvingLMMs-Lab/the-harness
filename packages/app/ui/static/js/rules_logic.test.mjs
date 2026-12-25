import test from 'node:test'
import assert from 'node:assert/strict'
import { ruleKey, collectRuleGroups } from './rules_logic.js'

test('the files of this computer come first, then those of each folder, and no two have the same key', () => {
    const files = (path) => ['AGENTS.md', 'CLAUDE.md'].map((name) => ({ scope: 'workspace', workspace: path, name }))
    const { groups, flat } = collectRuleGroups({
        files: [{ scope: 'global', name: 'AGENTS.md' }],
        workspaces: [{ workspace: '/App/terminal/b', title: 'Beta', files: files('/App/terminal/b') }, { workspace: '/App/terminal/a', title: 'Alpha', files: files('/App/terminal/a') }],
    })
    assert.deepEqual(groups.map((g) => g.label), ['Global', 'Workspace · Beta', 'Workspace · Alpha'])
    assert.equal(new Set(flat.map(ruleKey)).size, 5)
    assert.equal(ruleKey(flat[0]), 'global:AGENTS.md')
    assert.deepEqual(collectRuleGroups({}).groups, [])
})
