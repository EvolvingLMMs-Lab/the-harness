// One screen while a screenshot is taken: the shell lays a window over each, on the picture it
// took of that screen (shell/src-tauri/src/capture.rs). The windows close together.
import { setLanguage } from './i18n.js'
import { edit } from './capture.js'

const { invoke } = window.__TAURI_INTERNALS__
const query = new URLSearchParams(location.search)
setLanguage(query.get('language') || 'system')

// {width, height, windows} as JSON behind its length (4 bytes, little endian), then the
// width × height RGBA pixels.
async function picture() {
    const bytes = await invoke('capture_picture'), length = new DataView(bytes).getUint32(0, true)
    const about = JSON.parse(new TextDecoder().decode(new Uint8Array(bytes, 4, length))), canvas = document.createElement('canvas')
    canvas.width = about.width; canvas.height = about.height
    canvas.getContext('2d').putImageData(new ImageData(new Uint8ClampedArray(bytes, 4 + length), about.width, about.height), 0, 0)
    return { canvas, windows: about.windows }
}

const finish = (bytes = new Uint8Array()) => invoke('capture_finish', bytes)
try {
    const { canvas, windows } = await picture()
    let inserted = false
    const others = new BroadcastChannel('harness-capture')
    const editor = edit(canvas, {
        windows,
        over: true,
        insert: query.get('insert') === '1' && (async blob => { inserted = true; await finish(new Uint8Array(await blob.arrayBuffer())) }),
        onSelect: () => others.postMessage('select'), // one region at a time, on one screen
        onClose: () => { if (!inserted) finish() },
    })
    others.onmessage = () => editor.reset()
    // Shown once it is drawn: the screen stands still instead of flashing.
    requestAnimationFrame(() => requestAnimationFrame(() => invoke('capture_ready')))
    setTimeout(() => invoke('capture_ready'), 300) // a hidden window may draw no frame
} catch (e) {
    console.error(e)
    finish()
}
