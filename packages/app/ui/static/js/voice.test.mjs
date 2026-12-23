import test from 'node:test'
import assert from 'node:assert/strict'

globalThis.location ??= { search: '', origin: 'http://127.0.0.1' }
globalThis.navigator ??= { language: 'zh-CN' }
globalThis.document ??= { documentElement: { lang: 'zh-CN' }, querySelector: () => null }

let lastRequest = null
globalThis.fetch = async (url, opts = {}) => {
    lastRequest = { url, body: JSON.parse(opts.body || '{}') }
    return {
        ok: true,
        json: async () => ({ ok: true, text: '你好 Ghost Bot', language: 'zh', duration_ms: 420 }),
    }
}

globalThis.FileReader = class FakeFileReader {
    readAsDataURL() {
        this.result = 'data:audio/webm;base64,AQID'
        if (typeof this.onloadend === 'function') this.onloadend()
    }
}

const voice = await import('./voice.js')

test('voiceBarHtml renders inline dictation waveform bar with cancel, insert, and direct-send buttons', () => {
    const html = voice.voiceBarHtml()
    assert.ok(html.includes('class="pg-voice-bar"'))
    assert.ok(html.includes('class="vb-wave"'))
    assert.ok(html.includes('data-act="voice-cancel"'))
    assert.ok(html.includes('data-act="voice-done"'))
    assert.ok(html.includes('data-act="voice-send"'))
})

test('formatRecTime formats elapsed milliseconds as m:ss', () => {
    assert.equal(voice.formatRecTime(0), '0:00')
    assert.equal(voice.formatRecTime(4900), '0:04')
    assert.equal(voice.formatRecTime(65000), '1:05')
})

test('transcribeBlob sends audio_base64 and language hint to /api/app/voice', async () => {
    const blob = new Blob([new Uint8Array([1, 2, 3])], { type: 'audio/webm' })
    const text = await voice.transcribeBlob(blob, 'audio/webm')
    assert.equal(text, '你好 Ghost Bot')
    assert.equal(lastRequest.url, '/api/app/voice')
    assert.equal(lastRequest.body.action, 'transcribe')
    assert.equal(lastRequest.body.audio_base64, 'AQID')
    assert.equal(lastRequest.body.language, 'zh')
    assert.equal(voice.isTranscribing(), false)
})
