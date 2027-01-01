import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import {
    buildThreadMenuSpec,
    canCreateGroup,
    formatLastMessagePreview,
    formatThreadSummary,
    groupAvatarMembers,
    projectServerThread,
    projectTalkMessages,
    unread,
    unreadTotal,
    visibleThreads,
} from './talk_logic.js'

const jsDir = path.dirname(fileURLToPath(import.meta.url))
const staticDir = path.resolve(jsDir, '..')

const zh = (z) => z
const en = (_z, e) => e

describe('A3.1 Talk left list: sorting, hidden recovery, summary priority, unread & menu', () => {
    it('sorts pinned before unpinned by updated_ts desc, hides hidden threads, and recovers on search or new message', () => {
        const dmOld = projectServerThread({
            thread_id: 'th_dm_1', thread_type: 'dm', title: '', peer_id: 'amber',
            members: ['owner', 'amber'], pinned: false, muted: false, hidden: false,
            unread: 0, marked_unread: false, mention_me: false, updated_ts: 100,
            last_message: { kind: 'text', text: 'older message', created_at: 100 },
        }, { nameOf: id => id === 'amber' ? 'Amber' : id, myId: 'owner', tt: zh })

        const grpPinned = projectServerThread({
            thread_id: 'th_grp_1', thread_type: 'group', title: 'Core Team',
            members: ['owner', 'amber', 'reed'], pinned: true, muted: false, hidden: false,
            unread: 2, marked_unread: false, mention_me: false, updated_ts: 50,
            last_message: { kind: 'text', text: 'pinned group', sender_id: 'reed', created_at: 50 },
        }, { nameOf: id => ({ amber: 'Amber', reed: 'Reed' }[id] || id), myId: 'owner', tt: zh })

        const dmNew = projectServerThread({
            thread_id: 'th_dm_2', thread_type: 'dm', title: '', peer_id: 'reed',
            members: ['owner', 'reed'], pinned: false, muted: false, hidden: false,
            unread: 1, marked_unread: false, mention_me: false, updated_ts: 200,
            last_message: { kind: 'text', text: 'newer message', created_at: 200 },
        }, { nameOf: id => id === 'reed' ? 'Reed' : id, myId: 'owner', tt: zh })

        const dmHidden = projectServerThread({
            thread_id: 'th_dm_3', thread_type: 'dm', title: '', peer_id: 'mika',
            members: ['owner', 'mika'], pinned: false, muted: false, hidden: true,
            unread: 5, marked_unread: false, mention_me: false, updated_ts: 300,
            last_message: { kind: 'text', text: 'secret summary', created_at: 300 },
        }, { draft: 'pending draft note', nameOf: id => id === 'mika' ? 'Mika' : id, myId: 'owner', tt: zh })

        // Default list excludes hidden and puts pinned first, then updated_ts descending.
        assert.deepEqual(visibleThreads([dmOld, grpPinned, dmNew, dmHidden]).map(t => t.threadId), [
            'th_grp_1', 'th_dm_2', 'th_dm_1',
        ])

        // Group title has no leading '#' and DM falls back to peer display name.
        assert.equal(grpPinned.name, 'Core Team')
        assert.equal(dmOld.name, 'Amber')

        // Search matches hidden thread by name, preview, or draft.
        assert.deepEqual(visibleThreads([dmOld, dmHidden], 'mika').map(t => t.threadId), ['th_dm_3'])
        assert.deepEqual(visibleThreads([dmOld, dmHidden], 'secret').map(t => t.threadId), ['th_dm_3'])
        assert.deepEqual(visibleThreads([dmOld, dmHidden], 'draft note').map(t => t.threadId), ['th_dm_3'])

        // Incoming message restores hidden thread to visible list at top of unpinned group.
        const restored = projectServerThread({
            thread_id: 'th_dm_3', thread_type: 'dm', title: '', peer_id: 'mika',
            members: ['owner', 'mika'], pinned: false, muted: false, hidden: false,
            unread: 6, marked_unread: false, mention_me: false, updated_ts: 400,
            last_message: { kind: 'text', text: 'hello again', created_at: 400 },
        }, { existing: dmHidden, nameOf: id => id === 'mika' ? 'Mika' : id, myId: 'owner', tt: zh })
        assert.equal(restored.hidden, false)
        assert.deepEqual(visibleThreads([dmOld, grpPinned, dmNew, restored]).map(t => t.threadId), [
            'th_grp_1', 'th_dm_3', 'th_dm_2', 'th_dm_1',
        ])
    })

    it('enforces exact 4-level summary priority: [草稿] > [有人@你] > muted [N条] > preview', () => {
        const base = {
            draft: 'unfinished reply',
            mention_me: true,
            muted: true,
            unread: 3,
            preview: 'Reed：hi everyone',
        }
        // (1) Draft wins over mention_me and muted count
        assert.deepEqual(formatThreadSummary(base, { tt: zh }), {
            badgeText: '[草稿]',
            badgeHot: true,
            countPrefix: '',
            bodyText: 'unfinished reply',
        })
        // (2) Clearing draft reveals [有人@你] over muted [N条]
        assert.deepEqual(formatThreadSummary({ ...base, draft: '   ' }, { tt: zh }), {
            badgeText: '[有人@你]',
            badgeHot: true,
            countPrefix: '',
            bodyText: 'Reed：hi everyone',
        })
        // (3) Clearing mention_me reveals muted [N条]
        assert.deepEqual(formatThreadSummary({ ...base, draft: '', mention_me: false }, { tt: zh }), {
            badgeText: '',
            badgeHot: false,
            countPrefix: '[3条]',
            bodyText: 'Reed：hi everyone',
        })
        // (4) Unmuted or read shows plain preview
        assert.deepEqual(formatThreadSummary({ ...base, draft: '', mention_me: false, muted: false }, { tt: zh }), {
            badgeText: '',
            badgeHot: false,
            countPrefix: '',
            bodyText: 'Reed：hi everyone',
        })
        assert.deepEqual(formatThreadSummary({ ...base, draft: '', unread: 0 }, { tt: zh }), {
            badgeText: '',
            badgeHot: false,
            countPrefix: '',
            bodyText: 'Reed：hi everyone',
        })
    })

    it('formats sticker, image, file, task_ref, and recalled messages accurately in zh and en', () => {
        assert.equal(formatLastMessagePreview({ kind: 'sticker', sticker_id: 'aqing_ok' }, { tt: zh }), '[表情]')
        assert.equal(formatLastMessagePreview({ kind: 'sticker', sticker_id: 'aqing_ok' }, { tt: en }), '[Sticker]')
        assert.equal(formatLastMessagePreview({ kind: 'image', attachments: [{ id: 'a1', mime: 'image/png', name: 'pic.png' }] }, { tt: zh }), '[图片]')
        assert.equal(formatLastMessagePreview({ kind: 'image', attachments: [{ id: 'a1', mime: 'image/png', name: 'pic.png' }] }, { tt: en }), '[Image]')
        assert.equal(formatLastMessagePreview({ kind: 'file', attachments: [{ id: 'a2', mime: 'application/pdf', name: 'spec.pdf' }] }, { tt: zh }), '[文件]')
        assert.equal(formatLastMessagePreview({ kind: 'file', attachments: [{ id: 'a2', mime: 'application/pdf', name: 'spec.pdf' }] }, { tt: en }), '[File]')
        assert.equal(formatLastMessagePreview({ kind: 'task_ref', task_ref: { chat_id: 'c1', title: 'Fix bug' } }, { tt: zh }), '[工作区]')
        assert.equal(formatLastMessagePreview({ kind: 'task_ref', task_ref: { chat_id: 'c1', title: 'Fix bug' } }, { tt: en }), '[Workspace]')
        assert.equal(formatLastMessagePreview({ kind: 'recalled', recalled: true, text: 'secret' }, { tt: zh }), '已撤回一条消息')
        assert.equal(formatLastMessagePreview({ kind: 'text', recalled: true, text: 'secret' }, { tt: en }), 'Recalled a message')
        // Attachment-based fallback when kind is text with empty caption
        assert.equal(formatLastMessagePreview({ kind: 'text', text: '', attachments: [{ name: 'sticker-mika_sparkle.webp' }] }, { tt: zh }), '[表情]')
        assert.equal(formatLastMessagePreview({ kind: 'text', text: '', attachments: [{ name: 'shot.png', mime: 'image/png' }] }, { tt: zh }), '[图片]')
        assert.equal(formatLastMessagePreview({ kind: 'text', text: '', attachments: [{ name: 'notes.txt', mime: 'text/plain' }] }, { tt: zh }), '[文件]')
    })

    it('computes unread and excludes muted and hidden threads from global Rail unreadTotal', () => {
        const unmuted = { unread: 2, muted: false, hidden: false }
        const markedOnly = { unread: 0, marked_unread: true, muted: false, hidden: false }
        const mutedUnread = { unread: 7, muted: true, hidden: false }
        const mutedMarked = { unread: 0, marked_unread: true, muted: true, hidden: false }
        const hiddenUnread = { unread: 9, muted: false, hidden: true }

        assert.equal(unread(unmuted), 2)
        assert.equal(unread(markedOnly), 1)
        assert.equal(unread(mutedUnread), 7)
        assert.equal(unread(mutedMarked), 1)
        assert.equal(unreadTotal([unmuted, markedOnly, mutedUnread, mutedMarked, hiddenUnread]), 3)
    })

    it('uses current participant_id for 2x2 group avatars with zero owner hardcoding', () => {
        const groupThread = {
            memberIds: ['p_alice', 'owner', 'amber', 'reed', 'mika'],
        }
        // For non-owner participant p_alice, exclude p_alice and keep owner + partners (max 4).
        assert.deepEqual(groupAvatarMembers(groupThread, 'p_alice'), ['owner', 'amber', 'reed', 'mika'])
        // For owner, exclude owner and keep other members.
        assert.deepEqual(groupAvatarMembers(groupThread, 'owner'), ['p_alice', 'amber', 'reed', 'mika'])

        // projectTalkMessages also keys `mine` off myId, not hardcoded 'owner'.
        const msgs = projectTalkMessages([
            { msg_id: 'm1', msg_seq: 1, sender_id: 'p_alice', kind: 'text', text: 'hi', created_at: 10 },
            { msg_id: 'm2', msg_seq: 2, sender_id: 'owner', kind: 'text', text: 'hey', created_at: 11, reactions: { '👍': ['p_alice'] } },
            { msg_id: 'm3', msg_seq: 3, sender_id: 'amber', kind: 'recalled', recalled: true, text: '', created_at: 12 },
        ], { myId: 'p_alice', tt: zh })
        assert.equal(msgs[0].mine, true)
        assert.equal(msgs[1].mine, false)
        assert.deepEqual(msgs[1].reactions, [{ reaction: '👍', sender: 'p_alice' }])
        assert.equal(msgs[2].text, '已撤回一条消息')
    })

    it('gates group creation by talk.group.create permission', () => {
        assert.equal(canCreateGroup({ hasPermission: p => p === 'talk.group.create' }), true)
        assert.equal(canCreateGroup({ hasPermission: () => false }), false)
        assert.equal(canCreateGroup({ me: { permissions: ['talk.use'] } }), false)
        assert.equal(canCreateGroup({ me: { permissions: ['talk.use', 'talk.group.create'] } }), true)
    })

    it('builds the exact 1.2 §2 context menu without dead entries (no 独立窗口显示 or 收藏)', () => {
        const readThread = { pinned: false, muted: false, unread: 0, marked_unread: false }
        const unreadPinnedMuted = { pinned: true, muted: true, unread: 3, marked_unread: false }

        const m1 = buildThreadMenuSpec(readThread, { tt: zh })
        assert.deepEqual(m1.map(x => x === '-' ? '-' : x.label), [
            '置顶', '标为未读', '消息免打扰', '-', '不显示', '-', '删除',
        ])
        assert.equal(m1[m1.length - 1].danger, true)

        const m2 = buildThreadMenuSpec(unreadPinnedMuted, { tt: zh })
        assert.deepEqual(m2.map(x => x === '-' ? '-' : x.label), [
            '取消置顶', '标为已读', '取消免打扰', '-', '不显示', '-', '删除',
        ])

        const allLabels = [...m1, ...m2].filter(x => x !== '-').map(x => x.label).join(' ')
        assert.doesNotMatch(allLabels, /独立窗口|收藏/)
    })

    it('preserves Talk purity boundary, SSE wiring, zero localStorage state, and CSS token compliance', () => {
        const talkSrc = fs.readFileSync(path.join(jsDir, 'talk.js'), 'utf8')
        const appSrc = fs.readFileSync(path.join(jsDir, 'app.js'), 'utf8')
        const shellSrc = fs.readFileSync(path.join(jsDir, 'unified_shell.js'), 'utf8')
        const apiSrc = fs.readFileSync(path.join(jsDir, 'api.js'), 'utf8')
        const talkCss = fs.readFileSync(path.join(staticDir, 'talk.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')

        // Zero engineering controls in Talk page
        for (const forbidden of ['.pick.model', '.model-opts-menu', 'pg-diff', 'pg-term-drawer', 'term-host', 'xterm', 'pg-tree']) {
            assert.equal(talkSrc.includes(forbidden), false, `talk.js must not mount ${forbidden}`)
        }

        // prefs must NOT persist pinned/muted/hidden/flagged/seen
        assert.doesNotMatch(talkSrc, /prefs\.set\([^)]*(pinned|muted|hidden|flagged|seen)/)

        // Preserves A2.4 exports & code-block right-click passthrough
        assert.match(talkSrc, /stepThread\s*\(/)
        assert.match(talkSrc, /openFind\s*\(/)
        assert.match(talkSrc, /escape\s*\(/)
        assert.match(talkSrc, /\.cb,\s*pre code/)

        // Preserves `system` in SSE topics and registers talk.*/group.* events
        assert.match(appSrc, /topics:\s*['"]presence,approval,system,talk,group(?:,moments)?(?:,partner)?(?:,profile)?['"]/)
        for (const evType of [
            'talk.message.created', 'talk.message.recalled', 'talk.message.deleted',
            'talk.message.reacted', 'talk.thread.updated', 'talk.peer.patted',
            'group.updated', 'group.member.joined', 'group.member.left',
        ]) {
            assert.ok(appSrc.includes(`'${evType}'`), `app.js PLATFORM_EVENT_TYPES must register ${evType}`)
        }

        // unified_shell forwards SSE events to talk.onEvent
        assert.match(shellSrc, /talk\.onEvent\?\.\(evt\)/)

        // api.js exposes unified talk client
        for (const endpoint of ['/api/talk/threads', '/api/talk/dm', '/api/talk/create_group', '/api/talk/thread_act', '/api/talk/read']) {
            assert.ok(apiSrc.includes(endpoint), `api.js must wrap ${endpoint}`)
        }

        // talk.css has zero hardcoded hex colors
        const hexMatches = talkCss.match(/#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b/g) || []
        assert.deepEqual(hexMatches, [])
    })
})
