import test from 'node:test'
import assert from 'node:assert/strict'

if (typeof globalThis.location === 'undefined') {
    globalThis.location = { search: '', href: 'http://127.0.0.1/', origin: 'http://127.0.0.1' }
}
if (typeof globalThis.localStorage === 'undefined') {
    const store = new Map()
    globalThis.localStorage = {
        getItem: (k) => (store.has(k) ? store.get(k) : null),
        setItem: (k, v) => { store.set(k, String(v)) },
        removeItem: (k) => { store.delete(k) },
    }
}

const { ownerDisplayName, ownerInitial, applyMeProfile, renderOwnerProfileFieldsHtml } = await import('./owner_profile.js')
const { GLOBAL_PAGES, resolveSection, catalogPageTitle } = await import('./settings_logic.js')

test('settings_logic exposes account (My Profile / 个人资料) as first global page', () => {
    assert.equal(GLOBAL_PAGES[0], 'account')
    assert.equal(resolveSection('me'), 'account')
    assert.equal(resolveSection('owner'), 'account')
    assert.equal(catalogPageTitle('account', 'zh'), '个人资料')
    assert.equal(catalogPageTitle('account', 'en'), 'My Profile')
})

test('renderOwnerProfileFieldsHtml renders avatar preview, name, bio, and clear button state', () => {
    const htmlNoAvatar = renderOwnerProfileFieldsHtml({ display_name: '林深', bio: '独立开发者' })
    assert.match(htmlNoAvatar, /data-owner-av-clear hidden/)
    assert.match(htmlNoAvatar, /value="林深"/)
    assert.match(htmlNoAvatar, /独立开发者/)
    assert.match(htmlNoAvatar, /<span>林<\/span>/)

    const htmlWithAvatar = renderOwnerProfileFieldsHtml({
        display_name: '林深',
        bio: '独立开发者',
        avatar: { kind: 'asset', url: '/api/me/avatar?v=123' },
    })
    assert.doesNotMatch(htmlWithAvatar, /data-owner-av-clear hidden/)
    assert.match(htmlWithAvatar, /<img src="\/api\/me\/avatar\?v=123"/)
})

test('applyMeProfile updates app.me, app.ownerProfile, and refreshes rail and shell', () => {
    let refreshedMe = 0
    let refreshedAll = 0
    const app = {
        me: { participant_id: 'owner', display_name: 'Owner', bio: '' },
        ownerProfile: { owner_name: 'Owner', bio: '' },
        shell: { refreshMe: () => { refreshedMe++ } },
        refreshShell: (opts) => { if (opts?.all) refreshedAll++ },
    }
    applyMeProfile(app, {
        participant_id: 'owner',
        display_name: 'Alex',
        bio: 'Full-stack engineer',
        avatar: { kind: 'asset', url: '/api/me/avatar?v=99' },
    })
    assert.equal(ownerDisplayName(app.me), 'Alex')
    assert.equal(ownerInitial(app.me.display_name), 'A')
    assert.equal(app.me.bio, 'Full-stack engineer')
    assert.equal(app.ownerProfile.owner_name, 'Alex')
    assert.equal(app.ownerProfile.bio, 'Full-stack engineer')
    assert.equal(refreshedMe, 1)
    assert.equal(refreshedAll, 1)
})
