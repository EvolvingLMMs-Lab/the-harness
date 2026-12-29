// One page of the app's own modules and styles, in a real browser, for the *_browser tests.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { readFile, mkdtemp, rm } from 'node:fs/promises'
import { createServer } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const chrome = process.env.HARNESS_TEST_CHROME
// An outer process sandbox can prevent Chromium from starting its own nested sandbox.
const chromeFlags = process.env.HARNESS_TEST_CHROME_OUTER_SANDBOX === '1' ? ['--no-sandbox', '--disable-breakpad'] : []
const staticRoot = new URL('../packages/app/ui/static/', import.meta.url)

// Serves `page` with the app's styles and modules and returns what it wrote into #result.
export async function inChromium(page) {
    const profile = await mkdtemp(join(tmpdir(), 'harness-page-'))
    const server = createServer(async (req, res) => {
        const path = new URL(req.url, 'http://localhost').pathname
        if (path === '/') return res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }).end(page)
        const type = ['/app.css', '/unified_shell.css', '/tokens.css', '/moments.css', '/archive/archive.css'].includes(path) ? 'text/css'
            : /^\/archive\/fonts\/[a-z0-9-]+\.ttf$/.test(path) ? 'font/ttf'
            : /^\/(js|js\/pages|vendor)\/[a-z0-9_-]+\.js$/.test(path) ? 'text/javascript' : null
        if (!type) return res.writeHead(404).end()
        try {
            const data = await readFile(new URL(path.slice(1), staticRoot))
            res.writeHead(200, { 'Content-Type': type }).end(data)
        } catch { res.writeHead(404).end() }
    })
    try {
        await new Promise((resolve, reject) => server.once('error', reject).listen(0, '127.0.0.1', resolve))
        const result = await new Promise((resolve, reject) => {
            let stdout = '', stderr = ''
            const child = spawn(chrome, [...chromeFlags, '--headless', '--no-first-run', '--no-default-browser-check', '--disable-background-networking', '--lang=en', '--window-size=1280,900', '--dump-dom', '--virtual-time-budget=5000', '--user-data-dir=' + profile, 'http://127.0.0.1:' + server.address().port], { signal: AbortSignal.timeout(25000) })
            child.stdout.on('data', (s) => { stdout += s })
            child.stderr.on('data', (s) => { stderr += s })
            child.on('error', reject)
            child.on('close', (code) => resolve({ code, stdout, stderr }))
        })
        assert.equal(result.code, 0, result.stderr)
        const state = /<output id="result">(.*?)<\/output>/.exec(result.stdout)?.[1]
        assert.notEqual(state, undefined, result.stderr)
        return state
    } finally {
        server.closeAllConnections()
        await new Promise((resolve) => server.close(resolve))
        await rm(profile, { recursive: true, force: true, maxRetries: 3 })
    }
}

export const skip = !chrome && 'Set HARNESS_TEST_CHROME to an installed Chromium executable'
