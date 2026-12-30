import { describe, it } from 'node:test'
import assert from 'node:assert/strict'

globalThis.location = { search: '' }
const {
    roomAccess, roomPeople, roomWorkspaces, createRoom, updateRoom, roomTitle, removable, canAdd,
} = await import('./room_access.js')

const lobby = {
    id: 'lounge', membership_mode: 'open_default', members: [], workspace: null, can_manage: true,
}
const blue = {
    id: 'blue', title: 'Blue', membership_mode: 'explicit', members: ['a', 'b'],
    workspace: 'repo', can_manage: true,
}
const snapshot = {
    rooms: [lobby, blue], room: { id: 'blue' },
    members: [{ id: 'a', online: true }, { id: 'outside', online: true }],
}
const ack = room => ({ ok: true, data: { ok: true, room } })

describe('Room-specific access', () => {
    it('passes the room ID through action buttons without interpreting markup', async () => {
        const { ic } = await import('./ui.js')
        for (const act of ['commons-room-access', 'commons-room-menu']) {
            const button = ic('more', 'Room', { act, arg:'a"&b' })
            assert.ok(button.includes('data-arg="a&quot;&amp;b"'))
        }
        assert.doesNotMatch(ic('more', 'Other'), /data-arg/)
    })
    it('does not load restricted conversations just because the owner can manage them', async t => {
        const { agent, resetMeCache } = await import('./api.js')
        resetMeCache()
        const invited = { ...blue, id:'visible', members:['owner','b'] }
        const rooms = [lobby, blue, invited, { ...invited, id:'revoked', can_read:false },
            { ...lobby, id:'malformed', can_read:'true' }, { id:'old' }, { ...blue, id:'bad', members:'owner' }]
        t.mock.method(globalThis, 'fetch', async (u) => {
            if (String(u).startsWith('/api/me')) return Response.json({ participant_id: 'owner' })
            return Response.json({ room:lobby, rooms })
        })
        assert.deepEqual((await agent.commons()).rooms.map(r => r.id), ['lounge','visible','old'])
    })
    it('reports a revoked room to its caller without confusing it with a transient failure', async t => {
        const { agent } = await import('./api.js')
        const denied = []
        let code = 'unavailable'
        t.mock.method(globalThis, 'fetch', async () => Response.json({ code }, { status:400 }))
        const read = id => agent.commons(id, {}, () => denied.push(id))
        assert.equal(await read('blue'), null)
        code = 'forbidden'
        assert.equal(await read('other'), null)
        assert.deepEqual(denied, ['other'])
    })
    it('rechecks member changes against the room mode and creator on flat receipts', async () => {
        for (const state of [lobby, { ...blue, creator:'a' }]) {
            const calls = []
            const api = { commonsAct: async action => {
                calls.push(action)
                return { ok:true, data:{ ok:true, ...state, room:state.id } }
            } }
            await assert.rejects(updateRoom(api, state.id, 'remove_room_member', 'a'))
            assert.deepEqual(calls, ['room_info'])
        }
    })
    it('distinguishes room ACLs from global presence even when an invited member is offline', () => {
        assert.deepEqual(roomAccess(snapshot), blue)
        assert.equal(roomAccess(snapshot, 'other'), null)
        assert.equal(roomAccess({ room: { id:'blue', members: [] } }), null)
        assert.equal(roomAccess({ room: { ...blue, can_manage: 'true' } }), null)
        assert.deepEqual(roomPeople(snapshot, [{ id: 'b', name: 'Bee' }]).map(p => p.id), ['a', 'b'])
        assert.deepEqual(roomPeople({ ...snapshot, room: lobby }).map(p => p.id), ['a', 'outside'])
        assert.deepEqual(roomPeople({ room: { ...blue, members: [] }, members: snapshot.members }), [])
        assert.deepEqual(roomPeople({ room: { ...blue, members: null }, members: snapshot.members }), [])
        assert.deepEqual(roomPeople({ ...snapshot, room: { id: 'old' } }), snapshot.members)
    })
    it('offers connected project IDs, never local paths or the global space', () => {
        const places = [{ id: 'commons', kind: 'space' }, { id: 'repo', title: 'Project', kind: 'folder', folder: '/local/path' }, { id: 'ssh', kind: 'ssh' }]
        assert.deepEqual(roomWorkspaces(places).map(w => w.value), ['', 'repo', 'ssh'])
    })
    it('will not send a restricted or workspace-bound create to legacy hosts', async () => {
        const calls = []
        const old = {
            commons: async () => ({ room: { id:'lounge' }, members: [{ id:'b' }] }),
            commonsAct: async (...args) => { calls.push(args); return ack({ id:'blue' }) },
        }
        for (const members of [['a'], [], undefined]) {
            await assert.rejects(createRoom(old, { title:'Blue', members }))
        }
        await assert.rejects(createRoom(old, { title:'Blue', members:null, workspace:'repo' }))
        assert.deepEqual(calls, [])
        await createRoom(old, { title:'Blue', members:null })
        assert.deepEqual(calls, [['create_room', { room:'Blue', title:'Blue' }]])
    })
    it('sends selected IDs and workspace together and rejects conflicting room receipts', async () => {
        const calls = []
        let result = blue
        const api = {
            commons: async () => ({ room: lobby, rooms: [lobby] }),
            commonsAct: async (...args) => { calls.push(args); return ack(result) },
        }
        const intent = { title:' Blue ', members:['a', 'b', 'a'], workspace:' repo ' }
        assert.deepEqual(await createRoom(api, intent), blue)
        assert.deepEqual(calls, [['create_room', { room:'Blue', title:'Blue', members:['a','b'], workspace:'repo' }]])
        for (result of [{ ...blue, members:['a','c'] }, { ...blue, membership_mode:'open_default' }, { ...blue, workspace:null }]) {
            await assert.rejects(createRoom(api, intent))
        }
        assert.equal(calls.length, 4)
    })
    it('reads permissions before mutation, writes only this room and checks authoritative state', async () => {
        const calls = []
        let state = blue
        const api = {
            commonsAct: async (action, args) => {
                assert.equal(args.room, 'blue')
                if (action === 'room_info') return ack(state)
                calls.push([action, args])
                if (action === 'remove_room_member') state = { ...state, members: ['b'] }
                if (action === 'add_room_member') state = { ...state, members: ['b','a'] }
                if (action === 'set_room_workspace') state = { ...state, workspace: args.workspace }
                return { ok:true, data:{ ok:true, room:{ id:'blue' }, ...state } }
            },
        }
        state = { ...blue, can_manage:false }
        await assert.rejects(updateRoom(api, 'blue', 'remove_room_member', 'a'))
        state = lobby
        await assert.rejects(updateRoom(api, 'blue', 'set_room_workspace', null))
        assert.equal(calls.length, 0)
        state = blue
        await assert.rejects(updateRoom(api,'blue','other','a'))
        assert.deepEqual((await updateRoom(api,'blue','remove_room_member','a')).members, ['b'])
        assert.deepEqual((await updateRoom(api,'blue','add_room_member','a')).members, ['b','a'])
        assert.equal((await updateRoom(api,'blue','set_room_workspace',null)).workspace, null)
        assert.equal((await updateRoom(api,'blue','set_room_workspace','other')).workspace, 'other')
        assert.deepEqual(calls, [
            ['remove_room_member',{ room:'blue', member_id:'a' }],
            ['add_room_member',{ room:'blue', member_id:'a' }],
            ['set_room_workspace',{ room:'blue', workspace:null }],
            ['set_room_workspace',{ room:'blue', workspace:'other' }],
        ])
    })
    it('does not apply optimistic edits after a rejected or misrouted receipt', async () => {
        for (const result of [{ ok:false }, { ok:true, data:{ ok:false } }, ack(lobby), ack(blue), ack({ ...lobby,id:'blue' })]) {
            const api = { commonsAct: async action => action === 'room_info' ? ack(blue) : result }
            await assert.rejects(updateRoom(api,'blue','remove_room_member','a'))
        }
    })
    it('never accepts an existing room as a new restricted room', async () => {
        const api = {
            commons: async () => ({ room:lobby, rooms:[lobby,blue] }),
            commonsAct: async () => ack(blue),
        }
        await assert.rejects(createRoom(api, { title:'Blue', members:['a','b'], workspace:'repo' }))
    })
    it('names an unnamed room by who is in it, and never like one that exists', () => {
        const people = ['a','b','c','d'].map(id => ({ id, name:id.toUpperCase() }))
        const two = roomTitle(people.slice(0,2), false)
        assert.match(two, /^A.+B$/)
        assert.notEqual(roomTitle(people, false), roomTitle(people.slice(0,3), false))
        assert.equal(roomTitle(people.slice(0,2), false, [two.toLowerCase(), two + ' 2']), two + ' 3')
        assert.equal(roomTitle([], false), '')
        assert.ok(roomTitle([], true))
    })
    it('offers in and out only where the room takes it', () => {
        const info = { ...blue, creator:'a', members:['owner','a','b'] }
        assert.deepEqual(removable(info), ['b'])
        assert.deepEqual([canAdd(info), canAdd(lobby), canAdd({ ...info, can_manage:false }), canAdd(null)], [true,false,false,false])
        assert.deepEqual(removable({ ...info, can_manage:false }), [])
    })
})
