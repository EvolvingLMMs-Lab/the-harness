import test from 'node:test'
import assert from 'node:assert/strict'
import {
    parseFileMentionQuery,
    buildFileMentionItem,
    buildScopedFileMentionMenu,
} from './file_mention_logic.js'

const tt = (_zh, en) => en

test('parseFileMentionQuery splits directory prefix, filter, and parent', () => {
    assert.deepEqual(parseFileMentionQuery(''), {
        normalized: '',
        dirPrefix: '',
        nameFilter: '',
        parentDir: '',
    })
    assert.deepEqual(parseFileMentionQuery('packages/'), {
        normalized: 'packages/',
        dirPrefix: 'packages',
        nameFilter: '',
        parentDir: '',
    })
    assert.deepEqual(parseFileMentionQuery('packages/app/'), {
        normalized: 'packages/app/',
        dirPrefix: 'packages/app',
        nameFilter: '',
        parentDir: 'packages',
    })
    assert.deepEqual(parseFileMentionQuery('./packages\\app/comp'), {
        normalized: 'packages/app/comp',
        dirPrefix: 'packages/app',
        nameFilter: 'comp',
        parentDir: 'packages',
    })
})

test('directories drill into @file:<path>/ while files insert with trailing space', () => {
    const dirItem = buildFileMentionItem({ path: 'packages/app', dir: true }, { dirPrefix: 'packages', folder: 'repo', tt })
    assert.equal(dirItem.label, 'app/')
    assert.equal(dirItem.drill, '@file:packages/app/')
    assert.equal(dirItem.insert, undefined)

    const fileItem = buildFileMentionItem({ path: 'packages/app/host.py', dir: false }, { dirPrefix: 'packages/app', folder: 'repo', tt })
    assert.equal(fileItem.label, 'host.py')
    assert.equal(fileItem.insert, '@file:packages/app/host.py ')
    assert.equal(fileItem.drill, undefined)
})

test('buildScopedFileMentionMenu supports nested drill-down, Up navigation, and folder selection', () => {
    const menu = buildScopedFileMentionMenu({
        q: 'packages/app/',
        folder: 'the-harness',
        inDir: true,
        matches: [
            { path: 'packages/app/ui', name: 'ui', dir: true },
            { path: 'packages/app/host.py', name: 'host.py', dir: false },
        ],
        tt,
    })

    // Row 0: Up to packages/
    assert.equal(menu.items[0].back, true)
    assert.equal(menu.items[0].drill, '@file:packages/')
    // Row 1: Select current folder
    assert.equal(menu.items[1].currentDir, true)
    assert.equal(menu.items[1].insert, '@file:packages/app ')
    // Row 2: First child directory drills deeper
    assert.equal(menu.items[2].label, 'ui/')
    assert.equal(menu.items[2].drill, '@file:packages/app/ui/')
    // Row 3: Child file inserts
    assert.equal(menu.items[3].label, 'host.py')
    assert.equal(menu.items[3].insert, '@file:packages/app/host.py ')
    // Default focus lands on first child entry, not back or currentDir
    assert.equal(menu.index, 2)
})

test('buildScopedFileMentionMenu handles empty valid folder vs invalid directory prefix', () => {
    const emptyDir = buildScopedFileMentionMenu({
        q: 'docs/empty/',
        folder: 'repo',
        inDir: true,
        matches: [],
        tt,
    })
    assert.equal(emptyDir.items[0].drill, '@file:docs/')
    assert.equal(emptyDir.items[1].insert, '@file:docs/empty ')
    assert.equal(emptyDir.items[2].hint, true)
    assert.equal(emptyDir.items[2].label, 'Empty folder')
    // Focus falls back to selecting the current folder when empty
    assert.equal(emptyDir.index, 1)

    const missingDir = buildScopedFileMentionMenu({
        q: 'missing/dir/',
        folder: 'repo',
        inDir: false,
        matches: [],
        tt,
    })
    assert.equal(missingDir.items.some((it) => it.currentDir), false)
    assert.equal(missingDir.items[1].hint, true)
    assert.equal(missingDir.items[1].label, 'No matching files')

    // Missing inDir (e.g. SSH error or older helper) fails closed instead of claiming Empty folder
    const unknownDir = buildScopedFileMentionMenu({
        q: 'packages/app/',
        folder: 'remote',
        inDir: undefined,
        matches: [],
        tt,
    })
    assert.equal(unknownDir.items.some((it) => it.currentDir), false)
    assert.equal(unknownDir.items[1].hint, true)
    assert.equal(unknownDir.items[1].label, 'No matching files')
})

test('buildScopedFileMentionMenu omits Up row at workspace root and reports unavailable folder', () => {
    const rootMenu = buildScopedFileMentionMenu({
        q: '',
        folder: 'the-harness',
        inDir: true,
        matches: [
            { path: 'packages', name: 'packages', dir: true },
            { path: 'README.md', name: 'README.md', dir: false },
        ],
        tt,
    })
    assert.equal(rootMenu.items.some((it) => it.back), false)
    assert.equal(rootMenu.items[0].label, 'packages/')
    assert.equal(rootMenu.items[0].drill, '@file:packages/')
    assert.equal(rootMenu.items[1].label, 'README.md')
    assert.equal(rootMenu.items[1].insert, '@file:README.md ')
    assert.equal(rootMenu.index, 0)

    const unavailable = buildScopedFileMentionMenu({
        q: '',
        folder: null,
        matches: [],
        tt,
    })
    assert.equal(unavailable.items.length, 1)
    assert.equal(unavailable.items[0].hint, true)
    assert.equal(unavailable.items[0].label, 'Folder unavailable')
    assert.equal(unavailable.index, -1)
})
