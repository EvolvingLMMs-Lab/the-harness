import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'

const DATA_JS_PATH = path.resolve(import.meta.dirname, 'pages', 'data.js')

test('pages/data.js deletes partners via partners.remove(id) with clean 404/405 fallback', () => {
    const src = fs.readFileSync(DATA_JS_PATH, 'utf8')
    assert.match(src, /import\s*\{[^}]*\bpartners\b[^}]*\}\s*from\s*'\.\.\/api\.js'/)
    assert.match(src, /await\s+partners\.remove\(c\.id\)/)
    assert.match(
        src,
        /if\s*\(!r\.ok\s*&&\s*\(r\.status\s*===\s*404\s*\|\|\s*r\.status\s*===\s*405\s*\|\|\s*r\.code\s*===\s*'not_found'\)\)\s*\{\s*r\s*=\s*await\s+post\('\/api\/agent\/identity',\s*\{\s*action:\s*'delete',\s*id:\s*c\.id\s*\}\)/s,
    )
})
