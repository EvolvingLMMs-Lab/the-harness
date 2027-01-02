import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { formatThreadSummary, formatTypingLabel, formatTypingVerb } from './talk_logic.js'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const STATIC = path.resolve(HERE, '..')
const read = (rel) => fs.readFileSync(path.join(STATIC, rel), 'utf8')
const zh = (z) => z
const en = (_, e) => e

test('formatTypingVerb and formatTypingLabel apply progressive reassurance and group aggregation', () => {
    // 0-4s bubble stays pure 3-dot wave; header shows Typing
    assert.equal(formatTypingVerb('typing', { elapsedMs: 1200, bubble: true, tt: zh }), '')
    assert.equal(formatTypingVerb('typing', { elapsedMs: 1200, bubble: false, tt: zh }), '正在输入…')
    assert.equal(formatTypingVerb('thinking', { elapsedMs: 5000, bubble: true, tt: zh }), '正在思考…')
    assert.equal(formatTypingVerb('working', { elapsedMs: 1500, bubble: true, tt: en }), 'Working…')
    assert.equal(formatTypingVerb('working', { elapsedMs: 22000, bubble: true, tt: zh }), '仍在处理中…')

    // Group chat 1 / 2 / 3+ actor aggregation
    const names = { a: 'Neon', b: 'Opus', c: 'Mika' }
    const nameOf = (id) => names[id] || id
    assert.equal(formatTypingLabel(['a'], { isGroup: true, nameOf, elapsedMs: 1000, tt: zh }), 'Neon 正在输入…')
    assert.equal(formatTypingLabel(['a', 'b'], { isGroup: true, nameOf, elapsedMs: 1000, tt: zh }), 'Neon、Opus 正在输入…')
    assert.equal(formatTypingLabel(['a', 'b', 'c'], { isGroup: true, nameOf, elapsedMs: 6000, phase: 'working', tt: zh }), 'Neon 等 3 人正在处理…')
    assert.equal(formatTypingLabel(['a', 'b', 'c'], { isGroup: true, nameOf, elapsedMs: 6000, phase: 'working', tt: en }), 'Neon & 2 others are working…')
})

test('formatThreadSummary enforces Draft > Mention > Typing > Approval > Muted > Preview priority', () => {
    const base = { preview: '你好呀', unread: 0 }
    assert.equal(formatThreadSummary({ ...base, draft: '未发草稿' }, { tt: zh, typingText: '正在输入…', hasPendingApproval: true }).badgeText, '[草稿]')
    assert.equal(formatThreadSummary({ ...base, mention_me: true, unread: 1 }, { tt: zh, typingText: '正在输入…', hasPendingApproval: true }).badgeText, '[有人@你]')
    const typingSum = formatThreadSummary(base, { tt: zh, typingText: '正在处理…', hasPendingApproval: true })
    assert.equal(typingSum.activeText, '正在处理…')
    const apprSum = formatThreadSummary(base, { tt: zh, hasPendingApproval: true })
    assert.equal(apprSum.badgeText, '[待批准]')
    assert.equal(apprSum.badgeWarn, true)
})

test('SSE subscribes talk.typing, parses nested presence.updated, and renders four-touchpoint chat status', () => {
    const appJs = read('js/app.js')
    const talkJs = read('js/talk.js')
    const shellJs = read('js/unified_shell.js')
    const talkCss = read('talk.css')

    assert.match(appJs, /'talk\.typing'/)
    assert.match(shellJs, /talk\.syncRuntime\?\.\(\{/)
    assert.match(talkJs, /evt\.payload\?\.presence/)
    assert.match(talkJs, /class="tk-typing-slot"/)
    assert.match(talkJs, /class="tk-head-pic"/)
    assert.match(talkJs, /class="tk-avatar-dot"/)
    assert.match(talkJs, /class="tk-status-bar"/)
    assert.match(talkJs, /function renderTypingBubble\(/)
    assert.match(talkJs, /function syncStatusBanners\(/)
    assert.match(talkCss, /\.tk-typing-bubble/)
    assert.match(talkCss, /\.tk-avatar-dot/)
    assert.match(talkCss, /prefers-reduced-motion:\s*reduce/)
    assert.doesNotMatch(talkCss, /#[0-9a-fA-F]{3,8}\b/)
})
