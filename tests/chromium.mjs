// A page of the desktop app in a real Chromium, for the tests here that need layout, focus or colors. Offline: the page answers its own requests.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { createServer } from 'node:http'
import { tmpdir } from 'node:os'
import { extname, join } from 'node:path'

const INSTALLED = {
    win32: ['C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe', 'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe'],
    darwin: ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'],
    linux: ['/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser'],
}
const TYPES = { '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.svg': 'image/svg+xml', '.ttf': 'font/ttf', '.json': 'application/json' }
const LONGEST = 60_000 // milliseconds that one start of the browser may take

export const chrome = process.env.HARNESS_TEST_CHROME || (INSTALLED[process.platform] || []).find((path) => existsSync(path)) || ''
export const skip = !chrome && 'no Chromium is installed (HARNESS_TEST_CHROME)'
const staticRoot = new URL('../packages/app/ui/static/', import.meta.url)

function start(args) {
    // An outer process sandbox can prevent Chromium from starting its own nested sandbox.
    const flags = process.env.HARNESS_TEST_CHROME_OUTER_SANDBOX === '1' ? ['--no-sandbox', '--disable-breakpad'] : []
    return new Promise((resolve, reject) => {
        const child = spawn(chrome, [...flags, '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check', '--disable-extensions',
            '--disable-background-networking', ...args], { stdio: ['ignore', 'pipe', 'pipe'], signal: AbortSignal.timeout(LONGEST) })
        let out = '', err = ''
        child.stdout.on('data', (part) => { out += part })
        child.stderr.on('data', (part) => { err += part })
        child.on('error', reject)
        child.on('close', (code) => (code === 0 ? resolve(out) : reject(new Error(`Chromium exited with ${code}: ${err}`))))
    })
}

// An error that the page itself does not catch, such as a module that has not what another asks of it, is what is wrong.
const UNCAUGHT = `<script>for (const kind of ['error', 'unhandledrejection']) addEventListener(kind, (event) => {
    const result = document.querySelector('#result')
    if (result && result.textContent.trim() === 'RUNNING') result.textContent = 'FAIL: not caught: ' + (event.reason?.stack || event.message)
})</script>`

// What `page` (HTML; its scripts and styles are those of the app) has written into #result when its virtual time of `budget` milliseconds is over: "PASS", or what is wrong.
// With HARNESS_SCREENSHOT_DIR set it is also photographed, once for each of `shots`: { name: the query of the address }.
export async function inChromium(page, { lang = 'en', budget = 6000, size = '1280,820', shots = {} } = {}) {
    const server = createServer(async (request, response) => {
        const path = new URL(request.url || '/', 'http://127.0.0.1').pathname
        if (path === '/') return response.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }).end(page.replace(/<meta charset="utf-8">/, (found) => found + UNCAUGHT))
        try {
            const data = await readFile(new URL(path.slice(1), staticRoot))
            response.writeHead(200, { 'Content-Type': TYPES[extname(path)] || 'application/octet-stream' }).end(data)
        } catch { response.writeHead(404).end() }
    })
    const profile = await mkdtemp(join(tmpdir(), 'harness-chromium-'))
    try {
        await new Promise((resolve, reject) => server.once('error', reject).listen(0, '127.0.0.1', resolve))
        const address = `http://127.0.0.1:${server.address().port}/`
        const common = [`--user-data-dir=${profile}`, `--lang=${lang}`, `--window-size=${size}`, `--virtual-time-budget=${budget}`]
        const document = await start([...common, '--dump-dom', address])
        const result = /<output id="result"[^>]*>([\s\S]*?)<\/output>/.exec(document)?.[1]
        assert.notEqual(result, undefined, `the page has no #result: ${document.slice(0, 600)}`)
        const folder = process.env.HARNESS_SCREENSHOT_DIR
        if (folder) for (const [name, query] of Object.entries(shots)) await start([...common, `--screenshot=${join(folder, `${name}.png`)}`, `${address}?${query}`])
        return result.trim()
    } finally {
        server.closeAllConnections()
        await new Promise((resolve) => server.close(resolve))
        await rm(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 }).catch(() => {}) // Windows keeps what a process that just ended had open
    }
}
