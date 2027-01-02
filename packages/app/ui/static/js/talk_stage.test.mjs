import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import {
    collectThreadImages,
    extractMentions,
    formatSystemMessage,
    groupTalkReactions,
    isCommonsThread,
    mentionAtEnd,
    normalizeTalkAttachment,
    projectServerThread,
    projectTalkMessages,
    resolveTaskRefTarget,
    resolveUnreadDivider,
    talkMentionCandidates,
} from './talk_logic.js'

globalThis.window = globalThis.window || { addEventListener() {}, removeEventListener() {} }
globalThis.location = globalThis.location || { href: 'http://localhost/', search: '', pathname: '/', origin: 'http://localhost' }
globalThis.history = globalThis.history || { replaceState() {} }
globalThis.localStorage = globalThis.localStorage || { getItem: () => null, setItem() {}, removeItem() {} }
globalThis.document = globalThis.document || { documentElement: {} }

const { setLanguage } = await import('./i18n.js')
const { stepLightboxRotation } = await import('./attachments.js')
const { buildContextMenuSpec } = await import('./contextmenu.js')
const { found } = await import('./talk_history.js')
const { icon } = await import('./icons.js')

const jsDir = path.dirname(fileURLToPath(import.meta.url))
const staticDir = path.resolve(jsDir, '..')
const zh = (z) => z
const en = (_z, e) => e

describe('A3.2 Talk stage: reactions, mentions, unread divider, system msgs, lightbox, task_ref & context menu', () => {
    it('groupTalkReactions marks mine using arbitrary participant_id (zero hardcoded owner)', () => {
        const dict = { '👍': ['p_alice', 'amber'], '🎉': ['owner'] }
        const forAlice = groupTalkReactions(dict, 'p_alice')
        assert.deepEqual(forAlice, [
            { reaction: '👍', count: 2, mine: true, senders: ['p_alice', 'amber'] },
            { reaction: '🎉', count: 1, mine: false, senders: ['owner'] },
        ])

        const arr = [
            { reaction: '❤️', sender: 'owner' },
            { reaction: '❤️', sender: 'p_bob' },
        ]
        const forBob = groupTalkReactions(arr, 'p_bob')
        assert.deepEqual(forBob, [
            { reaction: '❤️', count: 2, mine: true, senders: ['owner', 'p_bob'] },
        ])
    })

    it('talkMentionCandidates and extractMentions filter live, exclude self, expand @all, and pair with mentionAtEnd', () => {
        const members = [
            { id: 'p_alice', name: 'Alice' },
            { id: 'amber', name: 'Amber Lin' },
            { id: 'reed', name: 'Reed' },
            { id: 'owner', name: 'Owner' },
        ]
        const allItems = talkMentionCandidates(members, 'p_alice', '', { tt: zh })
        assert.deepEqual(allItems.map(x => x.id), ['all', 'amber', 'reed', 'owner'])
        assert.equal(allItems[0].label, '所有人')
        assert.equal(allItems[0].isAll, true)

        const filtered = talkMentionCandidates(members, 'p_alice', 'amb', { tt: zh })
        assert.deepEqual(filtered.map(x => x.id), ['amber'])

        const filteredAll = talkMentionCandidates(members, 'p_alice', '所有', { tt: zh })
        assert.deepEqual(filteredAll.map(x => x.id), ['all'])

        const memberIds = members.map(m => m.id)
        assert.deepEqual(extractMentions('hello @amber and mail@reed', memberIds, 'p_alice'), ['amber'])
        assert.deepEqual(extractMentions('@all please check', memberIds, 'p_alice'), ['amber', 'reed', 'owner'])
        assert.deepEqual(extractMentions('@所有人 集合', memberIds, 'p_alice'), ['amber', 'reed', 'owner'])
        assert.deepEqual(extractMentions('@p_alice self mention', memberIds, 'p_alice'), [])

        // Whole-token deletion with Backspace
        assert.equal(mentionAtEnd('hi @amber ', 10, ['all', ...memberIds]), 3)
        assert.equal(mentionAtEnd('@all ', 5, ['all', ...memberIds]), 0)
    })

    it('resolveUnreadDivider finds the exact first unread peer message across lastReadMsgId, lastReadSeq, and fallback', () => {
        const msgs = [
            { id: 'm1', seq: 1, mine: false },
            { id: 'm2', seq: 2, mine: true },
            { id: 'm3', seq: 3, mine: false },
            { id: 'm4', seq: 4, mine: false },
        ]
        assert.equal(resolveUnreadDivider(msgs, { lastReadMsgId: 'm1', lastReadSeq: 1, startCount: 2 }), 'm3')
        assert.equal(resolveUnreadDivider(msgs, { lastReadMsgId: null, lastReadSeq: 2, startCount: 2 }), 'm3')
        assert.equal(resolveUnreadDivider(msgs, { lastReadMsgId: 'missing', lastReadSeq: 0, startCount: 1 }), 'm4')
        assert.equal(resolveUnreadDivider(msgs, { lastReadMsgId: 'm1', lastReadSeq: 1, startCount: 0 }), null)
    })

    it('formatSystemMessage formats pat events and group creation in zh and en', () => {
        const names = { p_alice: 'Alice', amber: 'Amber', reed: 'Reed' }
        const optsZh = { nameOf: id => names[id] || id, isMe: id => id === 'p_alice', tt: zh }
        const optsEn = { nameOf: id => names[id] || id, isMe: id => id === 'p_alice', tt: en }

        assert.equal(formatSystemMessage({ kind: 'system', text: 'p_alice patted amber' }, optsZh), '你拍了拍 Amber')
        assert.equal(formatSystemMessage({ kind: 'system', text: 'p_alice patted amber' }, optsEn), 'You patted Amber')
        assert.equal(formatSystemMessage({ kind: 'system', text: 'amber patted p_alice' }, optsZh), 'Amber 拍了拍你')
        assert.equal(formatSystemMessage({ kind: 'system', text: 'amber patted reed' }, optsZh), 'Amber 拍了拍 Reed')
        assert.equal(formatSystemMessage({ kind: 'system', text: 'p_alice patted p_alice' }, optsZh), '你拍了拍自己')
        assert.equal(formatSystemMessage({ kind: 'system', text: 'Group created: Core Team' }, optsZh), '群聊「Core Team」已创建')
        assert.equal(formatSystemMessage({ kind: 'system', text: 'Group created: Core Team' }, optsEn), 'Group "Core Team" created')
    })

    it('collectThreadImages gathers images across messages, excludes stickers/recalled, and stepLightboxRotation wraps 90-deg steps', () => {
        const msgs = [
            { id: 'm1', kind: 'image', files: [{ id: 'a1', filename: 'first.png', mime: 'image/png', size_bytes: 120, url: '/api/app/attachments/a1' }] },
            { id: 'm2', kind: 'sticker', sticker_id: 'aqing_ok', files: [] },
            { id: 'm3', kind: 'text', files: [{ id: 'a2', filename: 'sticker-aqing_ok.webp', mime: 'image/webp', url: '/api/app/attachments/a2' }] },
            { id: 'm4', kind: 'file', files: [{ id: 'a3', filename: 'spec.md', mime: 'text/markdown', size_bytes: 512, url: '/api/app/attachments/a3' }] },
            { id: 'm5', kind: 'recalled', recalled: true, files: [{ id: 'a4', filename: 'gone.png', mime: 'image/png', url: '/api/app/attachments/a4' }] },
            { id: 'm6', kind: 'text', files: [{ id: 'a5', filename: 'second.jpg', mime: 'image/jpeg', size_bytes: 340, url: '/api/app/attachments/a5' }] },
        ]
        const collected = collectThreadImages(msgs)
        assert.deepEqual(collected.map(x => [x.msgId, x.name, x.size]), [
            ['m1', 'first.png', 120],
            ['m6', 'second.jpg', 340],
        ])

        assert.equal(stepLightboxRotation(0, 90), 90)
        assert.equal(stepLightboxRotation(90, 90), 180)
        assert.equal(stepLightboxRotation(270, 90), 0)
        assert.equal(stepLightboxRotation(0, -90), 270)
        assert.equal(stepLightboxRotation(Number.NaN, 90), 90)
    })

    it('normalizes attachment filename/size_bytes into name/size and preserves canManage and task_ref targets in DM & group', () => {
        const att = normalizeTalkAttachment({ id: 'att_1', url: '/api/app/attachments/att_1', filename: 'contract.md', mime: 'text/markdown', size_bytes: 3400 })
        assert.equal(att.name, 'contract.md')
        assert.equal(att.filename, 'contract.md')
        assert.equal(att.size, 3400)
        assert.equal(att.size_bytes, 3400)

        const projected = projectTalkMessages([{
            msg_id: 'm10', msg_seq: 10, sender_id: 'linxi', kind: 'task_ref', text: '',
            attachments: [{ id: 'att_2', filename: 'shot.png', mime: 'image/png', size_bytes: 800, url: '/api/app/attachments/att_2' }],
            task_ref: { agent_id: 'linxi', work_chat: 'chat-abc123', label: 'API Review' },
            created_at: 1000,
        }], { myId: 'p_alice', tt: zh })
        assert.equal(projected[0].files[0].name, 'shot.png')
        assert.equal(projected[0].files[0].size, 800)

        // Works for both group and DM threads
        assert.deepEqual(resolveTaskRefTarget(projected[0], { group: true, id: 'th_grp_1' }), {
            agentId: 'linxi',
            workChat: 'chat-abc123',
            label: 'API Review',
        })
        assert.deepEqual(resolveTaskRefTarget({ task: { chat_id: 'c_dm', title: 'Fix bug' } }, { group: false, peerId: 'amber', chat: 'main' }), {
            agentId: 'amber',
            workChat: 'c_dm',
            label: 'Fix bug',
        })

        const grp = projectServerThread({
            thread_id: 'th_grp_1', thread_type: 'group', title: 'Ops',
            members: ['p_alice', 'amber'], can_manage: true, updated_ts: 50,
        }, { myId: 'p_alice', tt: zh })
        assert.equal(grp.canManage, true)

        const grpNoPerm = projectServerThread({
            thread_id: 'th_grp_2', thread_type: 'group', title: 'Readonly',
            members: ['p_alice', 'amber'], can_manage: false, updated_ts: 50,
        }, { myId: 'p_alice', tt: zh })
        assert.equal(grpNoPerm.canManage, false)
    })

    it('talk_history found() supports both task_ref and backward-compatible task alias', () => {
        const messages = [
            { id: '1', kind: 'text', text: 'hello', files: [] },
            { id: '2', kind: 'task_ref', text: '', files: [], task_ref: { agent_id: 'linxi', work_chat: 'c1', label: 'Deploy v2' } },
        ]
        assert.deepEqual(found(messages, 'task', '').map(m => m.id), ['2'])
        assert.deepEqual(found(messages, 'task_ref', '').map(m => m.id), ['2'])
        assert.deepEqual(found(messages, 'task_ref', 'deploy').map(m => m.id), ['2'])
    })

    it('contextmenu buildContextMenuSpec supports attFile with preview, save as, and conditional reveal', () => {
        setLanguage('en')
        const remote = buildContextMenuSpec({
            attFile: { name: 'api.md', url: '/api/app/attachments/att_1', localPath: '', canPreview: true },
        })
        assert.deepEqual(remote.map(x => x === '-' ? '-' : x.id), ['att-file-preview', 'att-file-save'])

        const local = buildContextMenuSpec({
            attFile: { name: 'api.md', url: '/api/app/attachments/att_1', localPath: 'C:\\tmp\\api.md', canPreview: true },
        })
        assert.deepEqual(local.map(x => x === '-' ? '-' : x.id), ['att-file-preview', 'att-file-save', 'att-file-reveal'])
        for (const it of local.filter(x => x !== '-')) {
            assert.doesNotMatch(icon(it.icon, 14), /<path d=""\/>/, `icon ${it.icon} must be defined`)
        }
    })

    it('enforces A3.2 architecture boundaries: zero /api/agent/* calls in talk.js, 120px sticker, 268px drawer, sleep bar, zero hex colors', () => {
        const talkSrc = fs.readFileSync(path.join(jsDir, 'talk.js'), 'utf8')
        const apiSrc = fs.readFileSync(path.join(jsDir, 'api.js'), 'utf8')
        const talkCss = fs.readFileSync(path.join(staticDir, 'talk.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')

        // Zero direct /api/agent/* calls or legacy agent client usage in talk.js
        assert.equal(talkSrc.includes('/api/agent/'), false, 'talk.js must not call /api/agent/* endpoints')
        assert.doesNotMatch(talkSrc, /\bagent\.(chat|commons|commonsAct|say|attach|chatsAct|queueAct|opened)\b/)
        assert.equal(talkSrc.includes('modelLabel'), false, 'talk.js must not display engineering model labels')

        // Preserves locked contracts
        assert.match(talkSrc, /e\.target\.closest\('\[data-act\], a, img\[data-att-img\], \.cb, pre code'\)/)
        for (const forbidden of ['.pick.model', '.model-opts-menu', 'pg-diff', 'pg-term-drawer', 'term-host', 'xterm', 'pg-tree']) {
            assert.equal(talkSrc.includes(forbidden), false, `talk.js must not contain ${forbidden}`)
        }

        // api.js exposes all A3.2 Talk + attachment + Commons files endpoints
        for (const ep of ['/api/talk/send', '/api/talk/msg_act', '/api/talk/search', '/api/app/attachments', '/files']) {
            assert.ok(apiSrc.includes(ep), `api.js must wrap ${ep}`)
        }
        assert.ok(talkSrc.includes('talkApi.files('), 'talk.js must load Commons shared files via talkApi.files')
        assert.ok(talkSrc.includes('data-commons-file'), 'talk.js must render clickable Commons shared file rows in group drawer')

        // CSS compliance: 120px sticker, 268px drawer, sleep bar, zero hex colors
        assert.match(talkCss, /\.tk-sticker\s*\{[^}]*max-width:\s*120px[^}]*max-height:\s*120px/)
        assert.match(talkCss, /\.tk-drawer\s*\{[^}]*268px/)
        assert.match(talkCss, /\.tk-sleep-bar\s*\{/)
        const hexMatches = talkCss.match(/#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b/g) || []
        assert.deepEqual(hexMatches, [])
    })

    it('isCommonsThread identifies th_commons_* group threads and excludes DMs and normal groups', () => {
        const lounge = projectServerThread({
            thread_id: 'th_commons_lounge',
            thread_type: 'group',
            title: 'Lounge',
            members: ['owner', 'xiaoman'],
            updated_ts: 100,
        }, { myId: 'owner', tt: zh })
        assert.equal(lounge.legacyRoomId, 'lounge')
        assert.equal(isCommonsThread(lounge), true)

        const regularGroup = projectServerThread({
            thread_id: 'th_grp_abc123',
            thread_type: 'group',
            title: 'Project',
            members: ['owner', 'xiaoman'],
            updated_ts: 100,
        }, { myId: 'owner', tt: zh })
        assert.equal(isCommonsThread(regularGroup), false)

        const dm = projectServerThread({
            thread_id: 'th_dm_1',
            thread_type: 'dm',
            members: ['owner', 'xiaoman'],
            updated_ts: 100,
        }, { myId: 'owner', tt: zh })
        assert.equal(isCommonsThread(dm), false)
    })
})
