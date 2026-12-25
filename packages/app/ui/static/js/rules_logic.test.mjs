import test from 'node:test'
import assert from 'node:assert/strict'
import { ruleKey, collectRuleGroups } from './rules_logic.js'

test('ruleKey disambiguates AGENTS.md across multiple projects', () => {
    assert.equal(ruleKey({ scope: 'global', name: 'AGENTS.md' }), 'global:AGENTS.md')
    assert.equal(ruleKey({ scope: 'project', place: 'p-alpha', name: 'AGENTS.md' }), 'project:p-alpha:AGENTS.md')
    assert.equal(ruleKey({ scope: 'project', place: 'p-beta', name: 'AGENTS.md' }), 'project:p-beta:AGENTS.md')
    assert.notEqual(
        ruleKey({ scope: 'project', place: 'p-alpha', name: 'AGENTS.md' }),
        ruleKey({ scope: 'project', place: 'p-beta', name: 'AGENTS.md' }),
    )
})

test('collectRuleGroups lists global and all registered projects', () => {
    const payload = {
        project: 'alpha',
        files: [
            { scope: 'global', name: 'AGENTS.md', exists: true },
            { scope: 'project', place: 'p-alpha', name: 'AGENTS.md', exists: true },
        ],
        projects: [
            {
                place: 'p-alpha',
                title: 'Alpha',
                active: true,
                files: [
                    { scope: 'project', place: 'p-alpha', name: 'AGENTS.md', exists: true },
                    { scope: 'project', place: 'p-alpha', name: 'CLAUDE.md', exists: false },
                ],
            },
            {
                place: 'p-beta',
                title: 'Beta',
                active: false,
                files: [
                    { scope: 'project', place: 'p-beta', name: 'AGENTS.md', exists: false },
                    { scope: 'project', place: 'p-beta', name: 'CLAUDE.md', exists: true },
                ],
            },
        ],
    }

    const { groups, flat } = collectRuleGroups(payload, { labels: { global: 'Global', project: 'Project' } })
    assert.deepEqual(groups.map((g) => g.label), ['Global', 'Project · Alpha', 'Project · Beta'])
    assert.deepEqual(flat.map(ruleKey), [
        'global:AGENTS.md',
        'project:p-alpha:AGENTS.md',
        'project:p-alpha:CLAUDE.md',
        'project:p-beta:AGENTS.md',
        'project:p-beta:CLAUDE.md',
    ])
})

test('collectRuleGroups falls back to legacy single-project files when projects[] is omitted', () => {
    const payload = {
        project: 'legacy-repo',
        files: [
            { scope: 'global', name: 'AGENTS.md', exists: true },
            { scope: 'project', name: 'AGENTS.md', exists: true },
            { scope: 'project', name: 'CLAUDE.md', exists: false },
        ],
    }
    const { groups, flat } = collectRuleGroups(payload)
    assert.deepEqual(groups.map((g) => g.label), ['Global', 'Project · legacy-repo'])
    assert.equal(flat.length, 3)
})
