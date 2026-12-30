// Single source of truth for structured tool-step, live-status, and checkpoint formatting.
// Consumed by both chat.js (conversation feed) and timeline.js (trajectory panel) so the
// same event never renders with divergent verbs, badges, command previews, or formatting.
import { esc, tt } from './i18n.js'

export function clipSingleLine(text, limit = 84) {
    const one = String(text || '').replace(/\s+/g, ' ').trim()
    return one.length > limit ? one.slice(0, limit - 1) + '…' : one
}

export function baseNameOf(path) {
    const clean = String(path || '').trim()
    if (!clean) return ''
    const parts = clean.split(/[\\/]/).filter(Boolean)
    return parts.length ? parts[parts.length - 1] : clean
}

export function formatCmd(cmd) {
    if (Array.isArray(cmd)) {
        return cmd.map((part) => {
            const s = String(part ?? '')
            return /\s/.test(s) && !/^["'].*["']$/.test(s) ? JSON.stringify(s) : s
        }).join(' ')
    }
    return String(cmd || '')
}

const GENERIC_SKILL_WORDS = new Set([
    'run', 'start', 'execute', 'command', 'run command', 'shell', 'bash', 'terminal', 'run_command', 'start_process',
    'read', 'read file', 'read_file', 'edit', 'edit file', 'edit_file', 'write', 'write file', 'write_file',
    'create', 'create file', 'delete', 'search', 'web_search', 'tool', 'skill',
    '运行', '运行命令', '读取', '读取文件', '编辑', '编辑文件', '写入', '新建', '搜索', '步骤',
])

export function isGenericSkillWord(text) {
    const clean = String(text || '').replace(/\s+/g, ' ').trim().toLowerCase()
    return !clean || GENERIC_SKILL_WORDS.has(clean)
}

export function cleanRunPreview(cmdFull, fallback = '', limit = 84) {
    let raw = String(cmdFull || '').trim()
    // Strip redundant leading "Run " / "Start " / "Execute " / "$ " prefix when a step falls back to its label.
    raw = raw.replace(/^(?:Run|Start|Execute|\$)\s+/i, '').trim()
    if (!raw || isGenericSkillWord(raw)) {
        const fb = String(fallback || '').replace(/^(?:Run|Start|Execute|\$)\s+/i, '').trim()
        return fb && !isGenericSkillWord(fb) ? clipSingleLine(fb, limit) : ''
    }
    // Inline python -c "..." with a leading # comment: surface the human intent comment.
    const pyComment = raw.match(/(?:^|\s)(?:"[^"]*python[^"]*"|[^\s]*python(?:\d+(?:\.\d+)*)?(?:\.exe)?)\s+-c\s+["']?\s*(?:\\r?\\n|\r?\n)*#\s*((?:(?!\\r|\\n)[^\r\n"'])+)/i)
    if (pyComment && pyComment[1] && pyComment[1].trim().length >= 3) {
        return clipSingleLine(`python: ${pyComment[1].trim()}`, limit)
    }
    // Strip verbose absolute executable paths (e.g. C:\Users\...\python.exe -> python).
    let simplified = raw.replace(
        /^(?:"(?:[A-Za-z]:\\|\/)[^"]*?[\\/]([^\\/"']+?)(?:\.exe)?"|(?:[A-Za-z]:\\|\/)[^\s]*?[\\/]([^\s\\/]+?)(?:\.exe)?)(?=\s|$)/i,
        (_, qName, bareName) => qName || bareName || '',
    )
    // Unwrap powershell -NoProfile -Command "..." wrappers to show the inner command.
    const psInner = simplified.match(/^(?:powershell|pwsh)(?:\.exe)?\s+(?:-[a-z]+\s+)*-(?:c|command)\s+["']?(.+?)["']?$/i)
    if (psInner && psInner[1]) simplified = psInner[1]
    return clipSingleLine(simplified || raw, limit)
}

const PY_BOILERPLATE_ASSIGN_RE = /^[a-zA-Z_]\w*\s*=\s*(?:[rRbBuUfF]{0,2}["'][^"']*["']|(?:os\.path\.join|pathlib\.Path|Path)\([^)]*\))\s*$/

export function summarizePythonCode(code, fallback = '', limit = 72) {
    const src = String(code || '').trim()
    if (!src) return clipSingleLine(String(fallback || '').split('\n')[0], limit)
    const lines = src.split(/\r?\n/).map((l) => l.trim()).filter(Boolean)
    if (!lines.length) return clipSingleLine(String(fallback || '').split('\n')[0], limit)

    // 1. Prefer a meaningful leading/inline section comment (e.g. "# Update i18n keys" or "# --- i18n.js ---").
    for (let i = 0; i < Math.min(lines.length, 8); i++) {
        const line = lines[i]
        if (!line.startsWith('#')) continue
        const cleaned = line.replace(/^#+\s*/, '').replace(/^[-=*#\s]+|[-=*#\s]+$/g, '').trim()
        if (cleaned.length >= 3) return clipSingleLine(cleaned, limit)
    }

    // 2. Surface explicit subprocess command list (e.g. subprocess.run(["npm", "run", "build"])).
    const subMatch = src.match(/subprocess\.(?:run|Popen|check_output|check_call|call)\(\s*\[([^\]]+)\]/)
    if (subMatch && subMatch[1]) {
        const parts = [...subMatch[1].matchAll(/["']([^"']+)["']/g)].map((m) => m[1].trim()).filter(Boolean)
        if (parts.length) return clipSingleLine(parts.join(' '), limit)
    }

    // 3. Pick the first substantive statement, skipping imports and boilerplate path/string assignments.
    let firstNonImport = ''
    for (const line of lines) {
        if (line.startsWith('#')) continue
        if (/^(?:import|from)\s+/.test(line)) continue
        if (!firstNonImport) firstNonImport = line
        if (PY_BOILERPLATE_ASSIGN_RE.test(line)) continue
        if (/^(?:def|class)\s+/.test(line)) continue
        return clipSingleLine(line, limit)
    }
    return clipSingleLine(firstNonImport || String(fallback || '').split('\n')[0] || lines[0], limit)
}

export function fileExtOf(path) {
    const base = baseNameOf(path)
    const dot = base.lastIndexOf('.')
    return dot > 0 && dot < base.length - 1 ? base.slice(dot + 1).toLowerCase().slice(0, 4) : ''
}

export function fileExtTone(ext) {
    if (['js', 'mjs', 'cjs', 'jsx'].includes(ext)) return 'js'
    if (['ts', 'tsx'].includes(ext)) return 'ts'
    if (ext === 'py') return 'py'
    if (['css', 'scss', 'less'].includes(ext)) return 'css'
    if (['md', 'markdown', 'mdx'].includes(ext)) return 'md'
    if (['json', 'jsonc', 'jsonl', 'toml', 'yaml', 'yml'].includes(ext)) return 'data'
    if (['sh', 'bash', 'zsh', 'ps1', 'bat', 'cmd'].includes(ext)) return 'sh'
    if (['rs', 'go', 'c', 'cpp', 'h', 'java'].includes(ext)) return 'code'
    return 'file'
}

export function fileExtBadgeHtml(path) {
    const ext = fileExtOf(path)
    return ext ? `<span class="ts-ext is-${esc(fileExtTone(ext))}">${esc(ext.toUpperCase())}</span>` : ''
}

export function skillCategory(skill) {
    const sk = String(skill || '').trim().toLowerCase()
    if (!sk) return ''
    if (sk === 'read' || sk === 'read_file' || sk.endsWith('.read') || sk.endsWith('.read_file')) return 'read'
    if (sk === 'write' || sk === 'write_file' || sk === 'edit' || sk === 'edit_file'
        || sk.endsWith('.write') || sk.endsWith('.write_file') || sk.endsWith('.edit') || sk.endsWith('.edit_file')) return 'write'
    if (sk === 'run' || sk === 'start' || sk === 'run_command' || sk === 'start_process'
        || sk === 'shell' || sk === 'bash' || sk.endsWith('.run') || sk.endsWith('.start')) return 'run'
    if (sk === 'web_search' || sk === 'search' || sk.endsWith('.web_search') || sk.endsWith('.search')) return 'web_search'
    if (sk === 'fetch' || sk === 'navigate' || sk.startsWith('browser')
        || ['click', 'type', 'screenshot', 'scroll', 'open_url', 'snapshot', 'hover', 'press'].includes(sk)) return 'browser'
    if (sk === 'mcp' || sk.startsWith('mcp.') || sk.startsWith('mcp:')) return 'mcp'
    return 'other'
}

export function readPathOf(s) {
    const a = s && s.args && typeof s.args === 'object' ? s.args : {}
    const r = s && s.result && typeof s.result === 'object' ? s.result : {}
    return String(a.path || a.file || r.path || '').trim()
}

export function readRangeInfo(s) {
    const a = s && s.args && typeof s.args === 'object' ? s.args : {}
    const r = s && s.result && typeof s.result === 'object' ? s.result : {}
    const startLine = r.start_line ?? a.start_line ?? null
    const endLine = r.end_line ?? a.end_line ?? null
    if (startLine != null) {
        const sNum = Number(startLine), eNum = endLine != null ? Number(endLine) : sNum
        const span = Number.isFinite(sNum) && Number.isFinite(eNum) && eNum !== sNum ? `#L${sNum}-${eNum}` : `#L${startLine}`
        return { startLine: Number.isFinite(sNum) ? sNum : null, endLine: Number.isFinite(eNum) ? eNum : null, text: span }
    }
    const off = r.offset ?? a.offset
    const nxt = r.next_offset
    const bytes = r.bytes
    if (typeof off === 'number' && typeof nxt === 'number' && nxt >= off) {
        return { startLine: null, endLine: null, offset: off, endOffset: nxt, text: `${off}–${nxt} B` }
    }
    if (typeof bytes === 'number') {
        return { startLine: null, endLine: null, offset: typeof off === 'number' ? off : 0, endOffset: (typeof off === 'number' ? off : 0) + bytes, text: `${bytes} B` }
    }
    return { startLine: null, endLine: null, text: '' }
}

export function localizeStatusLabel(raw) {
    const text = String(raw || '').trim()
    if (!text) return ''
    const low = text.toLowerCase().replace(/\.{3}$|…$/, '').trim()
    if (low === 'preparing workspace' || low === 'preparing the workspace') return tt('正在准备工作区…', 'Preparing workspace…')
    if (low === 'connecting to ssh') return tt('正在连接 SSH…', 'Connecting to SSH…')
    if (low === 'checking workspace') return tt('正在检查工作区…', 'Checking workspace…')
    return text
}

export function formatCheckpointSummary(cp) {
    if (!cp) return ''
    if (typeof cp === 'string') return clipSingleLine(cp, 48)
    if (typeof cp === 'object') {
        if (cp.sha) {
            const shortSha = String(cp.sha).trim().slice(0, 7)
            if (shortSha) return `${tt('快照', 'Snapshot')} ${shortSha}`
        }
        const name = cp.label || cp.name || cp.id || ''
        if (name && typeof name === 'string') return clipSingleLine(name, 48)
        return tt('工作区快照', 'Workspace snapshot')
    }
    return ''
}

// Unified semantic descriptor for any task_step record across chat feed and trajectory panel.
export function describeStep(step) {
    const s = step && typeof step === 'object' ? step : {}
    const a = s.args && typeof s.args === 'object' ? s.args : {}
    const r = s.result && typeof s.result === 'object' ? s.result : {}
    const kind = String(s.kind || 'step').trim()
    const errText = String(r.error || r.message || s.error || '').trim()

    if (kind === 'thought') {
        return {
            category: 'thought',
            verb: tt('思考', 'Thought'),
            target: clipSingleLine(s.text || '', 72),
            path: '',
            startLine: null,
            meta: '',
            exitCode: null,
            added: null,
            removed: null,
            error: '',
            badgeHtml: '',
        }
    }

    if (kind === 'cell') {
        const num = s.number != null ? `#${s.number}` : ''
        return {
            category: 'cell',
            verb: num ? `Python ${num}` : 'Python',
            target: clipSingleLine(s.code || s.label || tt('执行代码', 'Run cell'), 72),
            path: '',
            startLine: null,
            meta: '',
            exitCode: null,
            added: null,
            removed: null,
            error: errText || (s.status && s.status !== 'ok' && s.status !== 'finished' ? String(s.status) : ''),
            badgeHtml: '',
        }
    }

    if (kind === 'error') {
        return {
            category: 'error',
            verb: tt('错误', 'Error'),
            target: clipSingleLine(s.label || errText || tt('出错', 'Error'), 80),
            path: '',
            startLine: null,
            meta: '',
            exitCode: null,
            added: null,
            removed: null,
            error: errText || String(s.label || ''),
            badgeHtml: '',
        }
    }

    const cat = skillCategory(s.skill)
    if (cat === 'read') {
        const path = readPathOf(s)
        const base = baseNameOf(path)
        const range = readRangeInfo(s)
        const fallbackTitle = String(a.title || s.label || '').replace(/^Read\s+/i, '').trim()
        const target = base || (fallbackTitle && !isGenericSkillWord(fallbackTitle) ? clipSingleLine(fallbackTitle, 72) : '')
        return {
            category: 'read',
            verb: target ? tt('读取', 'Read') : tt('读取文件', 'Read file'),
            target,
            path,
            startLine: range.startLine,
            meta: range.text,
            exitCode: null,
            added: null,
            removed: null,
            error: errText,
            badgeHtml: path ? fileExtBadgeHtml(path) : '',
        }
    }

    if (cat === 'write') {
        const path = String(a.path || a.file || r.path || '').trim()
        const base = baseNameOf(path)
        const verb = r.created === true ? tt('新建', 'Create') : tt('编辑', 'Edit')
        const fallbackTitle = String(a.title || s.label || '').replace(/^(?:Write|Edit|Create|Delete)\s+/i, '').trim()
        const target = base || (fallbackTitle && !isGenericSkillWord(fallbackTitle) ? clipSingleLine(fallbackTitle, 72) : '')
        const added = typeof r.added === 'number' ? r.added : null
        const removed = typeof r.removed === 'number' ? r.removed : null
        let meta = ''
        if (added !== null || removed !== null) {
            meta = [added !== null ? `+${added}` : '', removed !== null ? `-${removed}` : ''].filter(Boolean).join(' ')
        } else if (typeof r.lines === 'number') {
            meta = tt(`${r.lines} 行`, `${r.lines} lines`)
        }
        return {
            category: 'write',
            verb: target ? verb : (r.created === true ? tt('新建文件', 'Create file') : tt('编辑文件', 'Edit file')),
            target,
            path,
            startLine: null,
            meta,
            exitCode: null,
            added,
            removed,
            error: errText,
            badgeHtml: path ? fileExtBadgeHtml(path) : '',
        }
    }

    if (cat === 'run') {
        const cmdFull = formatCmd(a.command ?? a.cmd ?? r.command ?? a.title ?? '')
        const preview = cleanRunPreview(cmdFull, s.label || '', 76)
        const exitCode = typeof r.exit_code === 'number' ? r.exit_code : null
        return {
            category: 'run',
            verb: preview ? tt('运行', 'Run') : tt('运行命令', 'Run command'),
            target: preview,
            path: '',
            startLine: null,
            meta: exitCode !== null && exitCode !== 0 ? `exit ${exitCode}` : '',
            exitCode,
            added: null,
            removed: null,
            error: errText,
            badgeHtml: '',
        }
    }

    if (cat === 'web_search') {
        const rawQuery = String(a.query || a.q || r.query || a.title || s.label || '').replace(/^Search\s+/i, '').trim()
        const query = isGenericSkillWord(rawQuery) ? '' : rawQuery
        const items = Array.isArray(r.items) ? r.items : []
        const count = typeof r.count === 'number' ? r.count : (typeof r.results === 'number' ? r.results : items.length)
        const meta = s.ok !== false && (items.length > 0 || typeof r.count === 'number' || typeof r.results === 'number')
            ? `(${tt(`${count} 条结果`, `${count} results`)})`
            : ''
        return {
            category: 'web_search',
            verb: tt('搜索', 'Search'),
            target: clipSingleLine(query, 72),
            path: '',
            startLine: null,
            meta,
            exitCode: null,
            added: null,
            removed: null,
            error: errText,
            badgeHtml: '',
        }
    }

    if (cat === 'browser') {
        const sk = String(s.skill || '').toLowerCase()
        const verb = sk === 'fetch'
            ? tt('抓取', 'Fetch')
            : (sk === 'navigate' || sk.endsWith('.navigate')
                ? tt('打开', 'Navigate')
                : (sk.startsWith('browser.') ? `${tt('浏览器', 'Browser')} · ${sk.slice(8)}` : tt('浏览器', 'Browser')))
        const target = String(a.url || r.url || a.target || a.selector || a.text || s.label || verb).trim()
        const status = r.status_code ?? r.status
        const title = String(r.title || '').trim()
        const metaParts = []
        if (status != null && status !== '') metaParts.push(String(status))
        if (title) metaParts.push(clipSingleLine(title, 48))
        return {
            category: 'browser',
            verb,
            target: clipSingleLine(target, 72),
            path: '',
            startLine: null,
            meta: metaParts.join(' · '),
            exitCode: null,
            added: null,
            removed: null,
            error: errText,
            badgeHtml: '',
        }
    }

    if (cat === 'mcp') {
        const sk = String(s.skill || '')
        const toolRaw = a.tool || a.name || (sk.toLowerCase().startsWith('mcp.') ? sk.slice(4) : (sk.toLowerCase().startsWith('mcp:') ? sk.slice(4) : '')) || s.label || 'tool'
        const toolName = a.server && !String(toolRaw).includes(a.server) ? `${a.server}/${toolRaw}` : String(toolRaw)
        const meta = s.ok === false && errText
            ? clipSingleLine(errText, 56)
            : (typeof r.summary === 'string' ? clipSingleLine(r.summary, 56) : '')
        return {
            category: 'mcp',
            verb: 'MCP',
            target: clipSingleLine(toolName, 72),
            path: '',
            startLine: null,
            meta,
            exitCode: null,
            added: null,
            removed: null,
            error: errText,
            badgeHtml: '',
        }
    }

    const verb = String(s.skill || kind || tt('步骤', 'Step'))
    const sub = a.path || a.url || a.query || a.name || a.key || (s.label && String(s.label) !== verb ? String(s.label) : '')
    return {
        category: 'other',
        verb,
        target: clipSingleLine(sub, 72),
        path: '',
        startLine: null,
        meta: '',
        exitCode: null,
        added: null,
        removed: null,
        error: errText,
        badgeHtml: '',
    }
}
