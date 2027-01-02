import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import {
    directRoute, mentionAtEnd, plain, threadKey, unreadTotal, visibleThreads,
} from './talk_logic.js'

globalThis.location = { search: '' }
const { found } = await import('./talk_history.js')

describe('Talk conversations', () => {
    it('prioritizes pinned conversations, restores hidden drafts in search and excludes muted unread', () => {
        const a = { name: 'A', time: 10, unread: 3, muted: true }
        const b = { name: 'B', time: 1, unread: 0, flagged: true, pinned: true }
        const c = { name: 'C', time: 2, unread: 4, draft: 'Avatar', hidden: true }
        assert.deepEqual(visibleThreads([a, b, c]), [b, a])
        assert.deepEqual(visibleThreads([a, b, c], 'aVat'), [c])
        assert.equal(unreadTotal([a, b, c]), 1)
    })
    it('only erases a complete mention of a known member, never part of a user address', () => {
        assert.equal(mentionAtEnd('hi @su ', 7, ['su']), 3)
        assert.equal(mentionAtEnd('hi @su ', 7, ['sun']), null)
        assert.equal(mentionAtEnd('mail@su', 7, ['su']), null)
        assert.equal(mentionAtEnd('@all ', 5, ['all']), 0)
    })
    it('keeps DM, room and alternate DM drafts independent', () => {
        const keys = [threadKey('a', true), threadKey('a', false), threadKey('a', false, 'moments'), threadKey('a:moments', false)]
        assert.equal(new Set(keys).size, 4)
    })
    it('requires a matching receipt and keeps its chat and moment until explicit send', () => {
        const receipt = { ok: true, peer_id: 'astra', peer_name: 'Astra', chat_id: 'dm-123', source_moment_id: '123', moment_excerpt: 'A flower' }
        assert.equal(directRoute('other', receipt), null)
        assert.equal(directRoute('astra', { ...receipt, ok: false }), null)
        assert.equal(directRoute('astra', { ...receipt, chat_id: '' }), null)
        assert.equal(directRoute('astra', { ...receipt, source_moment_id: [] }), null)
        assert.equal(directRoute('astra', { ...receipt, source_moment_id: '  ' }), null)
        assert.deepEqual(directRoute('astra'), { chat: 'main', reference: null })
        assert.deepEqual(directRoute('astra', receipt), {
            chat: 'dm-123',
            reference: { source_moment_id: '123', moment_excerpt: 'A flower' },
        })
    })
    it('shows a message on one line without its marks, and leaves the words alone', () => {
        assert.equal(plain('## Done\n- **two** `a_b` ~~old~~\n> see [the PR](https://x.y/1)'), 'Done two a_b old see the PR')
        assert.equal(plain('```python\nx = 1\n```'), 'x = 1')
        assert.equal(plain('2 * 3 * 4, snake_case, a ** b'), '2 * 3 * 4, snake_case, a ** b')
        assert.equal(plain(null), '')
    })
    it('searches what is said and attached, by kind, newest first', () => {
        const file = { name: 'plan.pdf', mime: 'application/pdf' }, image = { name: 'cat.png', mime: 'image/png' }
        const messages = [
            { id: '1', text: 'the **cursor** moved', files: [] },
            { id: '2', text: '', files: [file] },
            { id: '3', text: 'Cursor https://x.y', files: [image] },
            { id: '4', text: '', files: [], task: { title: 'Fix cursor' } },
        ]
        const ids = (kind, words = '') => found(messages, kind, words).map(m => m.id)
        assert.deepEqual(ids('all', 'CURSOR'), ['4', '3', '1'])
        assert.deepEqual(ids('all', 'plan'), ['2'])
        assert.deepEqual([ids('image'), ids('file'), ids('link'), ids('task')], [['3'], ['2'], ['3'], ['4']])
        assert.deepEqual(ids('image', 'nothing'), [])
    })
})
