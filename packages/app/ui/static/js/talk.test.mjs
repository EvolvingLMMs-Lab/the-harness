import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import {
    directMessages, directRoute, dispatch, groupMessages, mentionAtEnd,
    newGroupPosts, threadKey, unreadTotal, visibleThreads,
} from './talk_logic.js'

describe('Talk conversations', () => {
    it('projects just direct exchanges and keeps the ordering of same-burst replies', () => {
        const records = [
            { event:'model_request', text:'internal' },
            { event:'user', text:'delegated', delegated:true },
            { event:'user', text:'other owner', from_owner:false },
            { event:'user', seq:1, text:'hello', client_id:'id' },
            { event:'reply', seq:2, text:'A', reasoning:'hidden', burst_id:'b', burst_index:0 },
            { event:'reply', seq:3, text:'B', burst_id:'b', burst_index:1, source_moment_id:'p' },
            { event:'outcome', text:'internal' },
            { event:'user', seq:4, files:[{ id:'xyz', name:'A', url:'https://example.org' }] },
        ]
        const messages = directMessages(records,'o')
        assert.deepEqual(messages.map(m => m.seq),[1,2,3,4])
        assert.deepEqual(messages.map(m => m.mine),[true,false,false,true])
        assert.equal(messages[0].client,'id')
        assert.equal(messages[1].reasoning,undefined)
        assert.equal(messages[1].burst_index,0)
        assert.equal(messages[2].burst_index,1)
        assert.equal(messages[2].source_moment_id,'p')
        assert.equal(messages[3].files[0].url,undefined)
    })
    it('never displays lounge when a requested room has disappeared', () => {
        const data = { room:{ id:'lounge' },messages:[{ id:'a', seq:5, sender:'amber' },{ id:'b', seq:6, from_owner:true }] }
        assert.equal(groupMessages(data,'gone'),null)
        const messages = groupMessages(data,'lounge')
        assert.deepEqual(newGroupPosts(messages,4).map(m => m.id),['a'])
        assert.deepEqual(newGroupPosts(messages,5),[])
    })
    it('prioritizes pinned conversations, restores hidden drafts in search and excludes muted unread', () => {
        const a = { name:'A', time:10, unread:3, muted:true }
        const b = { name:'B', time:1, unread:0, flagged:true, pinned:true }
        const c = { name:'C', time:2, unread:4, draft:'Avatar', hidden:true }
        assert.deepEqual(visibleThreads([a,b,c]),[b,a])
        assert.deepEqual(visibleThreads([a,b,c],'aVat'),[c])
        assert.equal(unreadTotal([a,b,c]),1)
    })
    it('only erases a complete mention of a known member, never part of a user address', () => {
        assert.equal(mentionAtEnd('hi @su ',7,['su']),3)
        assert.equal(mentionAtEnd('hi @su ',7,['sun']),null)
        assert.equal(mentionAtEnd('mail@su',7,['su']),null)
        assert.equal(mentionAtEnd('@all ',5,['all']),0)
    })
    it('keeps DM, room and alternate DM drafts independent', () => {
        const keys = [threadKey('a', true), threadKey('a',false),threadKey('a',false,'moments'),threadKey('a:moments',false)]
        assert.equal(new Set(keys).size,4)
    })
    it('requires a matching receipt and keeps its chat and moment until explicit send', async () => {
        const receipt = { ok:true, peer_id:'astra', peer_name:'Astra', chat_id:'dm-123', source_moment_id:'123', moment_excerpt:'A flower' }
        assert.equal(directRoute('other',receipt),null)
        assert.equal(directRoute('astra',{ ...receipt, ok:false }),null)
        assert.equal(directRoute('astra',{ ...receipt, chat_id:'' }),null)
        assert.deepEqual(directRoute('astra'),{ chat:'main', reference:null })
        const target = { id:'astra', ...directRoute('astra',receipt) }
        const result = await dispatch({ say:(...args) => args },target,{ text:'hey', files:[{id:'file'}], client:'c', ...target.reference })
        assert.deepEqual(result,['astra','dm-123','hey',{ files:['file'], client_id:'c', source_moment_id:'123' }])
    })
    it('never posts a private attachment, source or excerpt to a shared room', () => {
        const agent = { commonsAct:(...args) => args }
        const target = { id:'r', group:true }
        const item = { text:'ok', files:[], client:'k', reply_to:'1', source_moment_id:'x', moment_excerpt:'private' }
        assert.throws(() => dispatch(agent,target,{ ...item,files:[{ id:'f' }] },'Alex'))
        assert.deepEqual(dispatch(agent,target,item,'Alex'),['send',{ room:'r', text:'ok', owner_name:'Alex', idempotency_key:'k', reply_to:'1' }])
    })
})
