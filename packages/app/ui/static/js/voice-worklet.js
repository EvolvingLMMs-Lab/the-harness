// AudioWorkletProcessor capturing mono Float32 PCM, downsampling to 16 kHz,
// and posting 200 ms chunks + RMS meter levels to the main thread.

const TARGET_RATE = 16000
const CHUNK_SAMPLES = 3200 // 200 ms @ 16 kHz

class HarnessVoiceCaptureProcessor extends AudioWorkletProcessor {
    constructor() {
        super()
        this._buffer = new Float32Array(CHUNK_SAMPLES)
        this._offset = 0
        this._ratio = (typeof sampleRate === 'number' && sampleRate > 0) ? (sampleRate / TARGET_RATE) : 1
        this._phase = 0
    }

    process(inputs) {
        const input = inputs && inputs[0]
        if (!input || !input.length) return true
        const channel = input[0]
        if (!channel || !channel.length) return true

        const ratio = this._ratio
        const len = channel.length
        if (Math.abs(ratio - 1) < 1e-6) {
            for (let i = 0; i < len; i++) {
                this._pushSample(channel[i])
            }
        } else {
            let pos = this._phase
            while (pos < len) {
                const idx = Math.floor(pos)
                const frac = pos - idx
                const a = channel[idx]
                const b = idx + 1 < len ? channel[idx + 1] : a
                this._pushSample(a + (b - a) * frac)
                pos += ratio
            }
            this._phase = pos - len
        }
        return true
    }

    _pushSample(v) {
        this._buffer[this._offset++] = v
        if (this._offset >= CHUNK_SAMPLES) {
            let sum = 0
            for (let i = 0; i < CHUNK_SAMPLES; i++) sum += this._buffer[i] * this._buffer[i]
            const rms = Math.sqrt(sum / CHUNK_SAMPLES)
            const out = this._buffer
            this._buffer = new Float32Array(CHUNK_SAMPLES)
            this._offset = 0
            this.port.postMessage({ pcm: out.buffer, rms }, [out.buffer])
        }
    }
}

registerProcessor('harness-voice-capture', HarnessVoiceCaptureProcessor)
