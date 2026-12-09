import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

globalThis.location ??= { origin: 'http://127.0.0.1', search: '' }
globalThis.window ??= { location: globalThis.location }
globalThis.document ??= { documentElement: { lang: 'en' } }

const i18n = await import('./i18n.js')
const { approvalCard } = await import('./chat.js')

test('approvalCard renders Allow for this place as option 3 with sequential shortcuts 1-4', () => {
    const rec = {
        id: 'apr_place_1',
        state: 'waiting',
        title: { en: 'Push commits to remote', zh: '推送提交到远端' },
        target: 'git push origin feat/demo',
        verb: 'send',
        effect: 'send',
        effect_label: { en: 'Send / Push', zh: '发送 / 推送' },
        place: 'harness-policy',
        authority: 'own',
    }

    i18n.setLanguage('en')
    const en = approvalCard(rec, { name: 'Neon', chat: 'c1', titles: {} })
    assert.match(en, /data-act="approve"[^>]*><kbd>1<\/kbd><span>Allow once<\/span>/)
    assert.match(en, /data-act="approve-session"[^>]*><kbd>2<\/kbd><span>Allow for this session<\/span>/)
    assert.match(en, /data-act="approve-place"[^>]*><kbd>3<\/kbd><span>Allow for this place<\/span>/)
    assert.match(en, /data-act="decline-why"[^>]*><kbd>4<\/kbd><span>Deny and explain<\/span><kbd>Esc<\/kbd>/)

    i18n.setLanguage('zh')
    const zh = approvalCard(rec, { name: 'Neon', chat: 'c1', titles: {} })
    assert.match(zh, /data-act="approve-place"[^>]*><kbd>3<\/kbd><span>本场所始终允许<\/span>/)
    assert.match(zh, /data-act="decline-why"[^>]*><kbd>4<\/kbd><span>拒绝并说明<\/span><kbd>Esc<\/kbd>/)
})

test('approvalCard omits Allow for this place on credentials, login, non-APPROVE effects, or missing place', () => {
    i18n.setLanguage('en')

    const noPlace = approvalCard({
        id: 'apr_no_place',
        state: 'waiting',
        title: { en: 'Push commits to remote', zh: '推送提交到远端' },
        effect: 'send',
    }, { name: 'Neon', titles: {} })
    assert.ok(noPlace.includes('data-act="approve-session"'))
    assert.ok(!noPlace.includes('data-act="approve-place"'))
    assert.match(noPlace, /data-act="decline-why"[^>]*><kbd>3<\/kbd>/)

    for (const sensitive of ['credentials', 'login']) {
        const html = approvalCard({
            id: `apr_${sensitive}`,
            state: 'waiting',
            title: { en: 'Sensitive', zh: '敏感操作' },
            effect: sensitive,
            place: 'harness-policy',
        }, { name: 'Neon', titles: {} })
        assert.ok(!html.includes('data-act="approve-session"'), sensitive)
        assert.ok(!html.includes('data-act="approve-place"'), sensitive)
        assert.match(html, /data-act="decline-why"[^>]*><kbd>2<\/kbd>/, sensitive)
    }

    const changeCard = approvalCard({
        id: 'apr_change',
        state: 'waiting',
        title: { en: 'Edit file', zh: '编辑文件' },
        effect: 'change',
        place: 'harness-policy',
    }, { name: 'Neon', titles: {} })
    assert.ok(changeCard.includes('data-act="approve-session"'))
    assert.ok(!changeCard.includes('data-act="approve-place"'))
    assert.match(changeCard, /data-act="decline-why"[^>]*><kbd>3<\/kbd>/)
})

test('approvalCard localizes "allowed for this place" in both ZH and EN', () => {
    const resolved = {
        id: 'apr_done_place',
        state: 'approved',
        reason: 'allowed for this place',
        title: { en: 'Push commits to remote', zh: '推送提交到远端' },
        effect: 'send',
        place: 'harness-policy',
    }
    i18n.setLanguage('zh')
    const zh = approvalCard(resolved, { name: 'Neon', titles: {} })
    assert.ok(zh.includes('本场所已允许'))
    assert.ok(!zh.includes('allowed for this place'))

    i18n.setLanguage('en')
    const en = approvalCard(resolved, { name: 'Neon', titles: {} })
    assert.ok(en.includes('Allowed for this place'))
})

test('app.js wires approve-place and thread.js maps keyboard shortcut 4 for 4-button cards', () => {
    const appSrc = readFileSync(new URL('./app.js', import.meta.url), 'utf8')
    const threadSrc = readFileSync(new URL('./thread.js', import.meta.url), 'utf8')
    assert.ok(appSrc.includes("on('approve-place', (n) => answer(n.dataset.arg, true, '', 'place'))"))
    assert.ok(threadSrc.includes('{ 1: 0, 2: 1, 3: 2, 4: 3 }'))
})

test('a cancelled card shows its actual reason on restart and timeout', () => {
    i18n.setLanguage('en')
    const card = { id: 'fixture', state: 'cancelled', what: 'Save fixture note' }
    const restarted = approvalCard({ ...card, reason: 'the host restarted while it waited' }, {})
    assert.match(restarted, /Cancelled on host restart/)
    assert.doesNotMatch(restarted, /Timed out|data-act="approve"/)
    assert.match(approvalCard({ ...card, reason: 'nobody answered in time' }, {}), /Timed out/)
})
