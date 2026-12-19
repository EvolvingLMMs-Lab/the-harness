import test from 'node:test'
import assert from 'node:assert/strict'

globalThis.location ??= { search: '', origin: 'http://127.0.0.1' }
globalThis.navigator ??= { language: 'zh-CN' }
globalThis.document ??= { documentElement: { lang: 'zh-CN' }, querySelector: () => null }
globalThis.URL.createObjectURL ??= () => 'blob:mock-audio'
globalThis.URL.revokeObjectURL ??= () => {}

const spokenRequests = []
const abortedRequests = []
const playedAudios = []

globalThis.fetch = async (_url, opts = {}) => {
    const body = JSON.parse(opts.body || '{}')
    spokenRequests.push(body.text)
    if (opts.signal) {
        opts.signal.addEventListener('abort', () => abortedRequests.push(body.text))
    }
    return {
        ok: true,
        headers: { get: (k) => (k.toLowerCase() === 'content-type' ? 'audio/mpeg' : '') },
        blob: async () => new Blob([new Uint8Array([1, 2, 3])], { type: 'audio/mpeg' }),
    }
}

globalThis.Audio = class FakeAudio {
    constructor(url) {
        this.url = url
        this.paused = false
        this.currentTime = 0
        this.src = url
        playedAudios.push(this)
    }
    play() {
        this.started = true
        return Promise.resolve()
    }
    pause() {
        this.paused = true
    }
}

const voice = await import('./voice.js')

test('splitSpeakableSentences splits complete first sentence while holding streaming tail', () => {
    const r1 = voice.splitSpeakableSentences('你好，我是 Ghost Bot。正在生成第二句')
    assert.deepEqual(r1.sentences, ['你好，我是 Ghost Bot。'])
    assert.equal(r1.remainder, '正在生成第二句')

    const r2 = voice.splitSpeakableSentences('先看代码：\n```python\nprint("hi")')
    assert.deepEqual(r2.sentences, [])
    assert.ok(r2.remainder.includes('```python'))
})

test('onChatPayload streams sentence #1 immediately and bargeIn stops playback + blocks rest of turn', async () => {
    spokenRequests.length = 0
    abortedRequests.length = 0
    playedAudios.length = 0
    voice.setTtsEnabled(true)

    const chatKey = 'ghost/main'
    // Initial load should not speak historical messages
    voice.onChatPayload(chatKey, { initial: true, unseen: [{ seq: 1, event: 'reply', text: '旧消息。' }] })
    assert.equal(spokenRequests.length, 0)

    // User sends a new message
    voice.onChatPayload(chatKey, { unseen: [{ seq: 2, event: 'user', text: '介绍一下你自己' }], nowBusy: true })

    // LLM streams sentence #1 + partial sentence #2 -> sentence #1 must fire immediately!
    voice.onChatPayload(chatKey, {
        live: { text: '你好！我是 Ghost Bot，平时重复事件走本地 0-token 反射树。另外我还可以' },
        nowBusy: true,
    })
    assert.deepEqual(spokenRequests, [
        '你好！',
        '我是 Ghost Bot，平时重复事件走本地 0-token 反射树。',
    ])

    // Wait a tick for FakeAudio.play() to begin on sentence #1 while sentence #2 stays queued
    await new Promise((r) => setTimeout(r, 10))
    assert.equal(playedAudios.length, 1)
    assert.equal(playedAudios[0].started, true)
    assert.equal(playedAudios[0].paused, false)

    // User starts typing -> instant Barge-in! Stops sentence #1 AND aborts queued sentence #2
    const stopped = voice.bargeIn('typing')
    assert.equal(stopped, true)
    assert.equal(playedAudios[0].paused, true)
    assert.ok(abortedRequests.includes('我是 Ghost Bot，平时重复事件走本地 0-token 反射树。'))
    assert.equal(voice.isSpeaking(), false)

    // Sentence #3 finishes streaming after barge-in -> must stay silent for this turn!
    voice.onChatPayload(chatKey, {
        live: { text: '你好！我是 Ghost Bot，平时重复事件走本地 0-token 反射树。另外我还可以复用 Claude Code。' },
        nowBusy: true,
    })
    assert.equal(spokenRequests.length, 2)

    // Turning voice mode OFF keeps future turns completely silent
    voice.setTtsEnabled(false)
    voice.onChatPayload(chatKey, { unseen: [{ seq: 3, event: 'user', text: '再说一句' }], nowBusy: true })
    voice.onChatPayload(chatKey, { live: { text: '这条不应该被朗读。' }, nowBusy: true })
    assert.equal(spokenRequests.length, 2)
})
