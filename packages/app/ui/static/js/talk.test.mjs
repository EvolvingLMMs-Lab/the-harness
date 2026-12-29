import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import {
    directMessages, directPage, directRoute, directStream, seenAmong, dispatch, groupMessages, mentionAtEnd,
    branchesUnread, latest, listed, newGroupPosts, plain, directNews, roomNews, mentionable, mentionsToIds, mentionsToNames, reactor, threadKey, unread, unreadTotal, visibleThreads, excerpt,
} from './talk_logic.js'

globalThis.location = { search: '' }
const { found, kindsIn } = await import('./talk_history.js')
const { WAVE, isWave, waveText } = await import('./talk_extras.js')
const { groupReactions, toggleReaction, highlightMentionsHtml } = await import('./commons.js')
const { setLanguage } = await import('./i18n.js')
globalThis.document ??= { documentElement: {} }
setLanguage('zh')

describe('Talk conversations', () => {
    it('keeps actual IDs and timestamps, including repeats of the same words, and excludes anonymous rows', () => {
        const a = { event:'reply', seq:4, id:'m:4', ts:80, time:90, text:'yes', burst_id:'b', burst_index:0 }
        const b = { ...a, id:undefined, message_id:'m:5', seq:5, ts:81, burst_index:1,
            source_ref:{ kind:'artifact' }, target_ids:['item-1'] }
        const rows = directMessages([b,a,{ ...a },{ event:'reply', text:'stray' },{ event:'user', seq:6, text:'old' }],'amber')
        assert.deepEqual(rows.map(m => [m.id,m.time]),[['m:4',80],['m:5',81],['seq:6',undefined]])
        assert.equal(rows[1].message_id,'m:5')
        assert.deepEqual(rows[1].source_ref,b.source_ref)
        assert.deepEqual(rows[1].target_ids,b.target_ids)
        assert.equal(rows[2].message_id,undefined)
        const group = groupMessages({ room:{ id:'r' },messages:[a,b,a] },'r')
        assert.deepEqual(group.map(m => [m.id,m.time]),[['m:4',80],['m:5',81]])
    })
    it('preserves a shared file without a caption and rejects empty non-shares', () => {
        const attachment = { uri:'file:///shared/card.html', kind:'file' }
        const rows = directMessages([
            { event:'reply',id:'file',seq:1,media:[attachment],has_shared_artifact:true },
            { event:'reply',id:'target',seq:2,has_shared_artifact:true },
            { event:'reply',id:'empty',seq:3,target_ids:['hidden'] },
            { event:'reply',seq:4,has_shared_artifact:true },
            { event:'reply',id:'old',seq:5,target_ids:[attachment.uri] },
            { event:'reply',id:'other',seq:6,has_shared_artifact:'true',source_ref:{ kind:'artifact' } },
        ],'peer')
        assert.deepEqual(rows.map(m=>m.id),['file','target'])
        assert.deepEqual(rows[0].media,[attachment])
        assert.equal(groupMessages({ room:{ id:'r' }, error:'denied' },'r'),null)
    })
    it('retains a share through sparse SSE updates only for the same real ID, and honors explicit clearing', () => {
        const msg = { event:'reply', seq:3, message_id:'msg-3', text:'caption', has_shared_artifact:true }
        const t = { id:'reed', messages:[] }
        const update = { event:'reply', message_id:msg.message_id, reactions:[{ reaction:'!' }] }
        Object.assign(t,directPage(t,{ records:[msg] },0))
        assert.equal(t.messages[0].has_shared_artifact,true)
        Object.assign(t,directPage(t,{ records:[update, { ...update, text:'edited' },
            { ...update, message_id:'msg-4', text:'edited', seq:4 }] }))
        assert.equal(t.messages.length,2)
        assert.equal(t.messages[0].has_shared_artifact,true)
        assert.equal(t.messages[0].seq,3)
        assert.equal(t.messages[0].text,'edited')
        assert.notEqual(t.messages[1].has_shared_artifact,true)
        for (const value of [false, 'true', null]) {
            const records = [{ ...update,has_shared_artifact:value }]
            const page = directPage(t,{ records })
            assert.notEqual(page.messages[0].has_shared_artifact,true)
            assert.equal(page.messages[0].text,'edited')
        }
        assert.notEqual(directPage(t,{ records:[{ ...update, text:'reset' }] },4).messages[0].has_shared_artifact,true)
        const burst = directMessages([msg, { ...update,text:'last' }], 'reed')
        assert.equal(burst[0].has_shared_artifact,true)
        const group = groupMessages({ room:{ id:'r' }, messages:[msg,{ ...update,text:'last' }] },'r')
        assert.equal(group[0].has_shared_artifact,true)
    })
    it('links a share receipt to its own server ID, never to a client key or an unrelated reply', async () => {
        const { confirmDelivery } = await import('./talk_logic.js')
        for (const data of [{ message_id:'s',has_shared_artifact:true },
            { message:{ id:'s',has_shared_artifact:true } }]) {
            const m = { id:'pending:abc', client:'abc', pending:true, mine:true, text:'Hello' }
            const t = { messages:[],pending:[m] }
            confirmDelivery(t,m,data)
            assert.equal(t.messages[0].message_id,'s')
            assert.equal(t.messages[0].has_shared_artifact,true)
            assert.equal(t.pending.length,0)
            confirmDelivery(t,m,data)
            assert.equal(t.messages.length,1)
        }
        const m = { id:'pending:c',client:'c',mine:true }
        const t = { messages:[{ id:'prior',mine:true,has_shared_artifact:false }], pending:[m] }
        confirmDelivery(t,m,{ queued:'job',has_shared_artifact:true })
        assert.equal(t.messages.length,1)
        assert.equal(t.pending.length,1)
        assert.notEqual(m.has_shared_artifact,true)
        confirmDelivery(t,m,{ message_id:'prior',has_shared_artifact:true })
        assert.equal(t.messages[0].has_shared_artifact,false)
    })
    it('retains arriving bubbles when a prior history request finishes late and honors later rewinds', () => {
        const a = { event:'reply', seq:2, id:'a', ts:80, text:'yes', burst_id:'b', burst_index:0, reactions:[{ reaction:'!' }] }
        const b = { ...a, id:'b', seq:4, ts:81, burst_index:1 }
        const c = { event:'user', id:'c', seq:6, ts:82, text:'hey', source_moment_id:'post-33', client_id:'key' }
        const t = { id:'violet', chat:'main', messages:[] }
        Object.assign(t,directPage(t,{ records:[a], newest_seq:3, has_more:true },0))
        assert.equal(t.cursor,3)
        Object.assign(t,directPage(t,{ records:[b] }))
        assert.deepEqual(t.messages.map(m=>m.id),['a','b'])
        Object.assign(t,directPage(t,{ records:[b,c,{ event:'step',seq:7,text:'hidden' }] }))
        Object.assign(t,directPage(t,{ records:[a,b], newest_seq:4, has_more:true },3))
        assert.deepEqual(t.messages.map(m=>m.id),['a','b','c'])
        assert.equal(t.cursor,7)
        assert.equal(t.more,true)
        assert.equal(t.messages[2].source_moment_id,'post-33')
        assert.equal(t.messages[2].client,'key')
        const reopened = directPage(t,{ records:[a,b,c], newest_seq:7 },7)
        assert.deepEqual(reopened.messages,t.messages)
        const rewound = directPage(t,{ records:[a], newest_seq:2 },7)
        assert.deepEqual(rewound.messages.map(m=>m.id),['a'])
        assert.equal(rewound.cursor,2)
    })
    it('keeps what was seen when messages were put before the others', () => {
        assert.equal(seenAmong({ seen:12, earlier:0 },40),52)
        assert.equal(seenAmong({ seen:52, earlier:40 },40),52)
        assert.equal(seenAmong({ seen:900 },40),null)
        assert.equal(seenAmong({ seen:null, earlier:0 },0),null)
    })
    it('subscribes once, delivers one frame at a time, and ignores the previous identity after switching', () => {
        const sources = [], seen = []
        const connect = (...args) => {
            const source = {
                args, closed:false, close() { this.closed = true },
                addEventListener(name,fn) { assert.equal(name,'chat'); this.read = fn },
                emit(data) { this.read({ data:JSON.stringify(data) }) },
            }
            sources.push(source)
            return source
        }
        const watcher = directStream(connect,(t,data) => {
            Object.assign(t,directPage(t,data))
            seen.push([t.id, ...t.messages.map(m => m.id)])
        })
        const amber = { id:'a', chat:'main', ready:true, cursor:3, messages:[] }
        const blue = { id:'b', chat:'main', ready:true, cursor:0, messages:[] }
        watcher.watch(amber)
        watcher.watch(amber)
        const frame = id => ({ chat:'main', records:[{ event:'reply', id:'m' + id, seq:id, text:'same' }] })
        assert.equal(sources.length,1)
        assert.deepEqual(sources[0].args,['a','main',3])
        sources[0].emit(frame(4))
        sources[0].emit(frame(5))
        watcher.watch(blue)
        assert.equal(sources[0].closed,true)
        sources[0].emit(frame(6))
        sources[1].emit({ ...frame(1), identity:'a' })
        sources[1].emit({ ...frame(1), chat:'other' })
        sources[1].emit(frame(1))
        assert.deepEqual(seen,[['a','m4'],['a','m4','m5'],['b','m1']])
        sources[1].onerror()
        assert.equal(sources[1].closed,true)
        watcher.watch(blue)
        assert.deepEqual(sources[2].args,['b','main',1])
        watcher.watch({ group:true, ready:true })
        assert.equal(sources.length,3)
        assert.equal(sources[2].closed,true)
    })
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
    it('has one row for an agent, with what is new and what was last in all of its conversations', () => {
        const branches = [{ chat:'c-1', title:'Tea', unread:2, updated:30, preview:'**ready**' }, { chat:'c-2', title:'Hall', unread:1, updated:5, preview:'x' }]
        const main = { name:'A', chat:'main', time:10, preview:'hi', unread:1, branches }, other = { name:'B', chat:'main', time:20, unread:0 }
        const branch = { name:'A', chat:'c-1', time:30, unread:2 }
        assert.deepEqual(listed([main,branch,other]),[main,other])
        assert.deepEqual(visibleThreads([other,branch,main]),[main,other])
        assert.deepEqual(visibleThreads([other,branch,main],'tea'),[main])
        assert.deepEqual(latest(main),{ time:30, preview:'ready' })
        main.elsewhere = branchesUnread(main)
        assert.equal(unread(main),4)
        assert.equal(unreadTotal([main,branch,other]),4)
        main.elsewhere = branchesUnread(main,'c-1')
        assert.equal(unread(main),2)
    })
    it('only erases a complete mention of a known member, never part of a user address', () => {
        assert.equal(mentionAtEnd('hi @su ',7,['su']),3)
        assert.equal(mentionAtEnd('hi @su ',7,['sun']),null)
        assert.equal(mentionAtEnd('mail@su',7,['su']),null)
        assert.equal(mentionAtEnd('@all ',5,['all']),0)
        assert.equal(mentionAtEnd('hi @Ann Lee ',12,['Ann','Ann Lee']),3) // a name can have spaces
        assert.equal(mentionAtEnd('你好 @阿青',6,['阿青']),3)
    })
    it('names people by name where one reads and writes, and by id in what is sent', () => {
        const people = mentionable([{ id:'owner', name:'Alex' },{ id:'qing', name:'阿青' },{ id:'ann', name:'Ann' },{ id:'lee', name:'Ann Lee' },{ id:'k1', name:'Kim' },{ id:'k2', name:'Kim' }],'所有人')
        const written = '@Ann Lee 和 @阿青 ，@Ann @k2 @所有人 @Anna a@Ann @nobody', sent = '@lee 和 @qing ，@ann @k2 @all @Anna a@Ann @nobody'
        assert.equal(mentionsToIds(written,people),sent)
        assert.equal(mentionsToNames(sent,people),written)
        assert.equal(highlightMentionsHtml('<p>@Ann Lee hi</p>',people.map(p => p.name)),'<p><span class="cm-mention">@Ann Lee</span> hi</p>')
    })
    it('takes what is new in a room from the host, unless more was read here since', () => {
        const info = { read_seq:3, unread:2, mentioned:true }, messages = [{ seq:4 },{ seq:5 },{ seq:6 }]
        assert.deepEqual(roomNews({},info,messages),{ seen:3, unread:2, mentioned:true })
        assert.deepEqual(roomNews({ seen:6 },info,messages),{ seen:6, unread:0, mentioned:false })
        assert.deepEqual(roomNews({ seen:5 },info,messages),{ seen:5, unread:1, mentioned:true })
    })
    it('takes what was read in another window for a direct conversation', () => {
        const messages = [{ seq:1 },{ seq:2, mine:true },{ seq:3 },{ seq:4 },{ seq:5, mine:true }]
        assert.deepEqual(directNews({},{ unread:2 },messages),{ seen:2, earlier:0, unread:2 })
        assert.deepEqual(directNews({ seen:1, earlier:0 },{ unread:0 },messages),{ seen:5, earlier:0, unread:0 })
        assert.deepEqual(directNews({ seen:1, earlier:0 },{ unread:1 },messages),{ seen:3, earlier:0, unread:1 })
        assert.deepEqual(directNews({ seen:5, earlier:0 },{ unread:2 },messages),{ seen:5, earlier:0, unread:0 })
        assert.deepEqual(directNews({ seen:1, earlier:0 },{ unread:3, earlier:2 },messages),{ seen:3, earlier:2, unread:1 })
    })
    it('counts only what is unread, not what waits for an answer', () => {
        const t = { name:'A', chat:'main', time:1, unread:0, asks:2, hidden:true }
        assert.equal(unread(t),0)
        assert.equal(unreadTotal([t]),0)
        assert.deepEqual(visibleThreads([t]),[t])
    })
    it('says who waved to whom, whoever did', () => {
        const names = { owner:'Alex', lin:'林夕', qing:'阿青' }, nameOf = m => names[m.sender]
        const direct = { name:'林夕' }, room = { name:'#设计', group:true }
        const says = (t, m) => { assert.ok(isWave(m)); return waveText(m,t,nameOf) }
        assert.equal(says(direct,{ mine:true, sender:'owner', text:WAVE }),'你向林夕挥了挥手')
        assert.equal(says(direct,{ sender:'lin', text:WAVE }),'林夕向你挥了挥手')
        assert.equal(says(room,{ mine:true, sender:'owner', text:WAVE }),'你向大家挥了挥手')
        assert.equal(says(room,{ mine:true, sender:'owner', text:'@qing ' + WAVE }),'你向阿青挥了挥手')
        assert.equal(says(room,{ sender:'lin', text:'@owner ' + WAVE }),'林夕向你挥了挥手')
        assert.equal(says(room,{ sender:'lin', text:'@qing ' + WAVE }),'林夕向阿青挥了挥手')
        assert.equal(isWave({ text:'hi ' + WAVE }),false)
    })
    it('keeps a reply and the reactions of a direct message', () => {
        const reactions = [{ participant:{ platform:'harness', account:'@user' }, reaction:'👍' },{ participant:{ object:'/Agent' }, reaction:'👍' }]
        const preview = { id:'/m/1', sender:'owner', excerpt:'hi' }
        const [m] = directMessages([{ event:'reply', id:'/m/2', seq:2, text:'yes', reply_to:'/m/1', reply_preview:preview, reactions }],'lin')
        assert.deepEqual([m.reply_to,m.reply_preview],['/m/1',preview])
        const names = { owner:'Alex', lin:'林夕' }
        assert.deepEqual(groupReactions(m.reactions.map(r => ({ ...r, name:names[r.sender] }))),[{ reaction:'👍', count:2, mine:true, senders:['Alex','林夕'] }])
    })
    it('reacts to a direct message through its conversation, and says why if that was not taken', async () => {
        const sent = [], m = { id:'/m/2', reaction_rev:0, reactions:[] }
        let answer = { ok:true, data:{ entered:true } }
        const agent = { exchange:async (...args) => { sent.push(args); return answer }, commonsAct:'the action of rooms' }
        const send = reactor(agent,{ id:'lin' })
        assert.equal(await toggleReaction('dm',m,'👍',send,() => {}),undefined)
        m.reactions = [{ reaction:'👍', sender:'owner' }]
        assert.equal(await toggleReaction('dm',m,'👍',send,() => {}),undefined)
        assert.deepEqual(sent,[false,true].map(removed => ['lin','chat','changed',{ object:'/m/2', content:{ change:'reaction', reaction:'👍', removed } }]))
        answer = { ok:true, data:{ entered:false, reason:'the world stands still' } }
        assert.equal(await toggleReaction('dm',m,'👍',send,() => {}),'the world stands still')
        assert.equal(reactor(agent,{ id:'r', group:true }),'the action of rooms')
    })
    it('sends a reply as one, and the passage only if one was quoted', async () => {
        const agent = { say:(...args) => args[3], commonsAct:(_,body) => body }
        for (const t of [{ id:'lin', chat:'main' },{ id:'r', group:true }]) {
            const whole = dispatch(agent,t,{ text:'yes', client:'k', reply_to:'/m/1' }), part = dispatch(agent,t,{ text:'yes', client:'k', reply_to:'/m/1', quote:'the door' })
            assert.deepEqual([whole.reply_to,'quote' in whole,part.quote],['/m/1',false,'the door'])
        }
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
        assert.equal(directRoute('astra',{ ...receipt, source_moment_id:[] }),null)
        assert.equal(directRoute('astra',{ ...receipt, source_moment_id:'  ' }),null)
        assert.deepEqual(directRoute('astra'),{ chat:'main', reference:null })
        const target = { id:'astra', ...directRoute('astra',receipt) }
        const result = await dispatch({ say:(...args) => args },target,{ text:'hey', files:[{id:'file'}], client:'c', ...target.reference })
        assert.deepEqual(result,['astra','dm-123',[{ type:'text', text:'hey' },{ type:'resource_link', uri:'attachment:file', name:'file' }],{ client_id:'c', source_moment_id:'123' }])
    })
    it('never posts a private attachment, source or excerpt to a shared room', () => {
        const agent = { commonsAct:(...args) => args }
        const target = { id:'r', group:true }
        const item = { text:'ok', files:[], client:'k', reply_to:'1', source_moment_id:'x', moment_excerpt:'private' }
        assert.throws(() => dispatch(agent,target,{ ...item,files:[{ id:'f' }] },'Alex'))
        assert.deepEqual(dispatch(agent,target,item,'Alex'),['send',{ room:'r', text:'ok', owner_name:'Alex', idempotency_key:'k', reply_to:'1' }])
    })
    it('shows a message on one line without its marks, and leaves the words alone', () => {
        assert.equal(plain('## Done\n- **two** `a_b` ~~old~~\n> see [the PR](https://x.y/1)'), 'Done two a_b old see the PR')
        assert.equal(plain('```python\nx = 1\n```'), 'x = 1')
        assert.equal(plain('2 * 3 * 4, snake_case, a ** b'), '2 * 3 * 4, snake_case, a ** b')
        assert.equal(plain(null), '')
        assert.equal(excerpt('…*重点**：`cursor.next()` - 一 | 文件 | 改动 | |---|---| | a.p'), '…重点：cursor.next() - 一 | 文件 | 改动 | | a.p')
    })
    it('searches what is said and attached, by kind, newest first', () => {
        const file = { name:'plan.pdf', mime:'application/pdf' }, image = { name:'cat.png', mime:'image/png' }
        const messages = [
            { id:'1', text:'the **cursor** moved', files:[] },
            { id:'2', text:'', files:[file] },
            { id:'3', text:'Cursor https://x.y', files:[image] },
            { id:'4', text:'look', files:[], about:'/App/terminal/C%3A%2Fcursor' },
            { id:'5', text:'', files:[], message_id:'5', has_shared_artifact:true },
        ]
        const ids = (kind, words = '') => found(messages,kind,words).map(m => m.id)
        assert.deepEqual(ids('all','CURSOR'),['4','3','1'])
        assert.deepEqual(ids('all','plan'),['2'])
        assert.deepEqual([ids('image'),ids('file'),ids('link'),ids('about')],[['3'],['5','2'],['3'],['4']])
        assert.deepEqual(ids('image','nothing'),[])
        assert.deepEqual(kindsIn(messages.slice(0,2)).map(k => k[0]),['all','file'])
    })
})
