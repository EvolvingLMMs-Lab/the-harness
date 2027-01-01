// Interactive four-layer execution trajectory & timeline panel (Chrome Network / DSH Trajectory style).
// Folds chat records (events, reactions, model calls + usage, task_step tool calls, legacy actions,
// and /api/lanes child spans) into a unified turn-aware timeline with:
//   - 3 horizontal projections: Active (idle-compressed real duration), Sequence (equal width), Wall (full clock)
//   - Turn boundaries, summary metrics, brush-to-zoom, hover crosshair & tooltip, search highlighting
//   - Turn-grouped step ledger + record inspector + click-to-jump into the left chat transcript.
import { esc, tt } from './i18n.js'
import { get } from './api.js'
import { icon } from './icons.js'
import { copy } from './ui.js'
import { clipSingleLine, describeStep, formatCheckpointSummary } from './steps.js'

const IDLE_GAP_SEC = 0.6
const IDLE_COMPRESS_KEEP = 0.12
const MIN_DRAG_PX = 4

// ── formatting helpers ──

export function formatDuration(sec) {
    if (typeof sec !== 'number' || !Number.isFinite(sec) || sec < 0) return ''
    if (sec < 0.001) return '<1ms'
    if (sec < 1) return `${Math.round(sec * 1000)}ms`
    if (sec < 60) return `${sec < 10 ? sec.toFixed(2) : sec.toFixed(1)}s`
    const m = Math.floor(sec / 60)
    const s = Math.round(sec % 60)
    return s ? `${m}m ${s}s` : `${m}m`
}

export function formatTokens(n) {
    if (typeof n !== 'number' || !Number.isFinite(n) || n <= 0) return '0'
    if (n < 1000) return String(Math.round(n))
    if (n < 100000) return `${(n / 1000).toFixed(1)}k`
    if (n < 1000000) return `${Math.round(n / 1000)}k`
    return `${(n / 1000000).toFixed(2)}M`
}

export function formatClock(t, withSeconds = true) {
    if (typeof t !== 'number' || !Number.isFinite(t)) return ''
    const d = new Date(t * 1000)
    const hh = String(d.getHours()).padStart(2, '0')
    const mm = String(d.getMinutes()).padStart(2, '0')
    if (!withSeconds) return `${hh}:${mm}`
    const ss = String(d.getSeconds()).padStart(2, '0')
    return `${hh}:${mm}:${ss}`
}

function clip(text, max = 64) {
    return clipSingleLine(text, max)
}

function stripControlXml(text) {
    const raw = String(text || '').trim()
    if (!raw) return ''
    if (/^<\s*(?:python|done|finish|wait|action)\b/i.test(raw)) return ''
    return raw.replace(/<\s*(?:python|done|finish|wait|action)\b[\s\S]*$/i, '').trim()
}

function normalizeUsage(u) {
    if (!u || typeof u !== 'object') return null
    const input = Number(u.input_tokens ?? u.prompt_tokens ?? u.input ?? 0) || 0
    const output = Number(u.output_tokens ?? u.completion_tokens ?? u.output ?? 0) || 0
    const cacheRead = Number(u.cache_read_input_tokens ?? u.cache_read_tokens ?? u.cached_tokens ?? u.cache_read ?? 0) || 0
    const reasoning = Number(u.reasoning_tokens ?? u.thinking_tokens ?? 0) || 0
    const total = Number(u.total_tokens ?? (input + output)) || (input + output)
    if (!input && !output && !cacheRead && !reasoning && !total) return null
    return { input, output, cacheRead, reasoning, total }
}

function prettyJson(v) {
    if (v === undefined || v === null) return ''
    if (typeof v === 'string') return v
    try { return JSON.stringify(v, null, 2) } catch { return String(v) }
}

function describeTaskStep(r) {
    const d = describeStep(r)
    const subtitle = [d.target, d.meta].filter(Boolean).join(' ')
    return { title: d.verb, subtitle, error: d.error, stepDesc: d }
}

function isStepFailed(r) {
    if (!r) return false
    if (r.ok === false || r.kind === 'error') return true
    if (r.kind === 'cell' && r.status && r.status !== 'ok' && r.status !== 'finished') return true
    return false
}

// ── 1. Fold chat records into a four-layer trajectory model ──

export function fold(records, now = Date.now() / 1000, extraLanes = []) {
    const list = Array.isArray(records) ? records : []
    const lanesMap = new Map()
    const marks = []
    const spans = []
    const turns = []
    const turnBoundaries = []
    const runs = []

    const ensureLane = (key, labelText, kind, order) => {
        if (!lanesMap.has(key)) lanesMap.set(key, { key, label: labelText, kind, order, spans: [] })
        return lanesMap.get(key)
    }

    // Pre-scan which turns have structured skill steps so redundant succeeded cell wrappers are elided
    // (mirrors chat.js groupTaskSteps to avoid double-counting duration and cluttering the ledger).
    const turnHasSkills = new Set()
    {
        let tNum = 0
        for (const r of list) {
            if (!r) continue
            if (r.event === 'user') tNum += 1
            else if (r.event === 'task_step' && r.kind === 'skill') turnHasSkills.add(tNum)
        }
    }

    let currentTurn = 0
    let turnInfo = null
    const ensureTurn = (tNum, time, title = '', seq = null) => {
        let existing = turns.find((x) => x.turn === tNum)
        if (!existing) {
            existing = {
                turn: tNum,
                time,
                seq,
                title: title || (tNum === 0 ? tt('自治活动', 'Autonomous') : tt(`第 ${tNum} 轮`, `Turn ${tNum}`)),
                spanIds: [],
            }
            turns.push(existing)
        }
        return existing
    }

    let nextId = 1
    const pushSpan = (laneKey, laneLabel, laneKind, laneOrder, spanData) => {
        const lane = ensureLane(laneKey, laneLabel, laneKind, laneOrder)
        const id = spanData.id || `sp-${nextId++}`
        const s = {
            id,
            laneKey,
            laneLabel,
            laneKind,
            turn: spanData.turn ?? currentTurn,
            seq: spanData.seq ?? null,
            focusSeq: spanData.focusSeq ?? spanData.seq ?? null,
            ...spanData,
        }
        if (typeof s.start === 'number' && typeof s.end === 'number' && s.end < s.start) {
            s.end = s.start
        }
        if (s.duration == null && typeof s.start === 'number' && typeof s.end === 'number') {
            s.duration = Math.max(0, s.end - s.start)
        }
        lane.spans.push(s)
        spans.push(s)
        const tObj = ensureTurn(s.turn, s.start)
        tObj.spanIds.push(id)
        return s
    }

    let pendingReq = null
    let lastModelSpan = null
    const openActions = []

    for (let idx = 0; idx < list.length; idx++) {
        const r = list[idx]
        if (!r) continue
        const t = r.time
        if (typeof t !== 'number' || !Number.isFinite(t)) continue
        const ev = r.event

        if (ev === 'user') {
            currentTurn += 1
            const filesCnt = Array.isArray(r.files) ? r.files.length : 0
            const summary = clip(r.text || (filesCnt ? tt(`${filesCnt} 个附件`, `${filesCnt} attachment(s)`) : ''), 60)
            turnInfo = ensureTurn(currentTurn, t, summary, r.seq ?? null)
            turnBoundaries.push({ turn: currentTurn, time: t, seq: r.seq ?? null, label: `T${currentTurn}` })
            marks.push({ time: t, cls: 'said', seq: r.seq ?? null, label: summary })
            pushSpan('events', tt('事件', 'Events'), 'events', 0, {
                kind: 'user',
                cls: 'said',
                status: 'done',
                start: t,
                end: t,
                duration: 0,
                point: true,
                title: tt('用户消息', 'User'),
                subtitle: summary || (filesCnt ? tt(`${filesCnt} 个附件`, `${filesCnt} files`) : ''),
                preview: r.text || '',
                input: r.text || '',
                output: filesCnt ? { files: r.files } : null,
                seq: r.seq ?? null,
                focusSeq: r.seq ?? null,
            })
            lastModelSpan = null
        } else if (ev === 'reaction') {
            const title = r.node ? `${tt('反应', 'Reaction')} · ${r.node}` : tt('反应树触发', 'Reaction')
            const sub = clip(r.about || r.answer || '', 72)
            marks.push({ time: t, cls: 'event', seq: r.seq ?? null, label: title })
            pushSpan('events', tt('事件', 'Events'), 'events', 0, {
                kind: 'reaction',
                cls: 'reaction',
                status: 'done',
                start: t,
                end: t,
                duration: 0,
                point: true,
                title,
                subtitle: sub,
                input: { node: r.node, path: r.path, about: r.about },
                output: r.answer !== undefined ? r.answer : null,
                seq: r.seq ?? null,
                focusSeq: r.seq ?? null,
            })
        } else if (ev === 'event') {
            const d = r.data || r
            const title = d.name || d.from || r.kind || tt('外部事件', 'Event')
            const sub = clip(d.text || r.text || '', 72)
            marks.push({ time: t, cls: 'event', seq: r.seq ?? null, label: title })
            pushSpan('events', tt('事件', 'Events'), 'events', 0, {
                kind: 'event',
                cls: 'event',
                status: 'done',
                start: t,
                end: t,
                duration: 0,
                point: true,
                title,
                subtitle: sub,
                input: r.data || r,
                seq: r.seq ?? null,
                focusSeq: r.seq ?? null,
            })
        } else if (ev === 'learned') {
            const title = tt('学习更新', 'Learned')
            const sub = clip([r.kind, r.name, r.scope].filter(Boolean).join(' · '), 72)
            pushSpan('events', tt('事件', 'Events'), 'events', 0, {
                kind: 'learned',
                cls: 'learned',
                status: 'done',
                start: t,
                end: t,
                duration: 0,
                point: true,
                title,
                subtitle: sub,
                output: { kind: r.kind, name: r.name, scope: r.scope, place: r.place },
                seq: r.seq ?? null,
                focusSeq: r.seq ?? null,
            })
        } else if (ev === 'checkpoint') {
            pushSpan('events', tt('事件', 'Events'), 'events', 0, {
                kind: 'checkpoint',
                cls: 'checkpoint',
                status: 'done',
                start: t,
                end: t,
                duration: 0,
                point: true,
                title: tt('检查点', 'Checkpoint'),
                subtitle: formatCheckpointSummary(r.checkpoint),
                output: { checkpoint: r.checkpoint, target_seq: r.target_seq },
                seq: r.seq ?? null,
                focusSeq: r.target_seq ?? r.seq ?? null,
            })
        } else if (ev === 'interrupted') {
            if (pendingReq) {
                const dur = Math.max(0, t - pendingReq.time)
                pushSpan('model', tt('模型', 'Model'), 'model', 1, {
                    kind: 'model',
                    cls: 'failed',
                    status: 'failed',
                    start: pendingReq.time,
                    end: t,
                    duration: dur,
                    model: pendingReq.model || '',
                    role: pendingReq.role || 'main',
                    title: pendingReq.model || tt('模型调用', 'Model'),
                    subtitle: tt('已中断', 'Interrupted'),
                    error: r.reason || tt('已中断', 'Interrupted'),
                    seq: r.seq ?? pendingReq.seq ?? null,
                    focusSeq: r.seq ?? null,
                })
                pendingReq = null
            }
            marks.push({ time: t, cls: 'failed', seq: r.seq ?? null, label: r.reason || 'interrupted' })
            pushSpan('events', tt('事件', 'Events'), 'events', 0, {
                kind: 'interrupted',
                cls: 'failed',
                status: 'failed',
                start: t,
                end: t,
                duration: 0,
                point: true,
                title: tt('执行中断', 'Interrupted'),
                subtitle: clip(r.reason || '', 72),
                error: r.reason || tt('已停止', 'Stopped'),
                seq: r.seq ?? null,
                focusSeq: r.seq ?? null,
            })
        } else if (ev === 'model_request') {
            pendingReq = r
        } else if (ev === 'model_reply') {
            const start = pendingReq && typeof pendingReq.time === 'number' ? pendingReq.time : t
            const dur = Math.max(0, t - start)
            const modelName = (pendingReq && pendingReq.model) || r.model || ''
            const role = r.role || (pendingReq && pendingReq.role) || 'main'
            const usage = normalizeUsage(r.usage)
            const ttft = (typeof r.first_token_time === 'number' && r.first_token_time >= start && r.first_token_time <= t)
                ? (r.first_token_time - start) : null
            const cleanText = stripControlXml(r.text || '')
            const preview = clip(cleanText, 80)
            const label = modelName || (role !== 'main' && role !== 'dialogue' ? `${tt('模型', 'Model')} (${role})` : tt('模型推理', 'Model'))
            const isErr = Boolean(r.error)
            lastModelSpan = pushSpan('model', tt('模型', 'Model'), 'model', 1, {
                kind: 'model',
                cls: isErr ? 'failed' : 'model',
                status: isErr ? 'failed' : 'done',
                start,
                end: t,
                duration: dur,
                ttft,
                model: modelName,
                role,
                usage,
                title: label,
                subtitle: preview || (role !== 'main' && role !== 'dialogue' ? role : ''),
                preview: cleanText || r.text || '',
                _hasTextSubtitle: Boolean(preview || (role !== 'main' && role !== 'dialogue')),
                _toolHints: [],
                input: pendingReq ? { model: modelName, role, messages: pendingReq.messages, memory_revision: pendingReq.memory_revision } : null,
                output: r.text || r.error || null,
                error: r.error ? String(r.error) : '',
                seq: r.seq ?? (pendingReq && pendingReq.seq) ?? null,
                focusSeq: r.seq ?? null,
            })
            pendingReq = null
        } else if (ev === 'reply') {
            // Attach final visible reply seq & text to the immediately preceding model span for accurate jump-to-chat
            if (lastModelSpan && lastModelSpan.turn === currentTurn) {
                if (r.seq != null) lastModelSpan.focusSeq = r.seq
                if (r.text) {
                    lastModelSpan.preview = r.text
                    lastModelSpan.subtitle = clip(r.text, 80)
                    lastModelSpan.output = r.text
                }
            } else {
                pushSpan('model', tt('模型', 'Model'), 'model', 1, {
                    kind: 'model',
                    cls: 'model',
                    status: 'done',
                    start: t,
                    end: t,
                    duration: 0,
                    point: true,
                    title: tt('回复', 'Reply'),
                    subtitle: clip(r.text || '', 80),
                    preview: r.text || '',
                    output: r.text || '',
                    seq: r.seq ?? null,
                    focusSeq: r.seq ?? null,
                })
            }
        } else if (ev === 'task_step') {
            const k = r.kind || 'step'
            if (k === 'think' || k === 'status') continue
            if (k === 'thought') {
                const text = String(r.text || '').trim()
                if (!text) continue
                const secRaw = typeof r.seconds === 'number' ? r.seconds : 0
                const dur = Number.isFinite(secRaw) && secRaw > 0 ? secRaw : 0
                const start = typeof r.start_time === 'number' && Number.isFinite(r.start_time)
                    ? r.start_time
                    : Math.max(0, t - dur)
                pushSpan('model', tt('模型', 'Model'), 'model', 1, {
                    kind: 'thought',
                    stepKind: 'thought',
                    cls: 'model',
                    status: 'done',
                    start,
                    end: t,
                    duration: dur,
                    title: tt('思考', 'Thought'),
                    subtitle: clip(text, 72),
                    preview: text,
                    output: text,
                    seq: r.seq ?? null,
                    focusSeq: r.seq ?? null,
                    stepKey: r.seq != null ? `s:${r.seq}` : null,
                })
                continue
            }
            const failed = isStepFailed(r)
            if (k === 'cell' && !failed && turnHasSkills.has(currentTurn)) continue
            const secRaw = typeof r.seconds === 'number'
                ? r.seconds
                : (r.result && typeof r.result.seconds === 'number' ? r.result.seconds : 0)
            const dur = Number.isFinite(secRaw) && secRaw > 0 ? secRaw : 0
            const start = typeof r.start_time === 'number' && Number.isFinite(r.start_time)
                ? r.start_time
                : Math.max(0, t - dur)
            const desc = describeTaskStep(r)
            if (lastModelSpan && lastModelSpan.turn === currentTurn && !lastModelSpan._hasTextSubtitle && Array.isArray(lastModelSpan._toolHints)) {
                const hint = [desc.title, desc.stepDesc && desc.stepDesc.target].filter(Boolean).join(' ')
                if (hint) {
                    lastModelSpan._toolHints.push(hint)
                    const count = lastModelSpan._toolHints.length
                    lastModelSpan.subtitle = count === 1
                        ? `→ ${clip(hint, 64)}`
                        : `→ ${clip(lastModelSpan._toolHints[0], 44)} (+${count - 1})`
                }
            }
            pushSpan('tools', tt('工具', 'Tools'), 'tools', 2, {
                kind: 'tool',
                stepKind: k,
                skill: r.skill || k,
                cls: failed ? 'failed' : 'done',
                status: failed ? 'failed' : 'done',
                start,
                end: t,
                duration: dur,
                title: desc.title,
                subtitle: desc.subtitle,
                stepDesc: desc.stepDesc,
                error: desc.error,
                input: r.args !== undefined ? r.args : (r.code ? { code: r.code } : null),
                output: r.result !== undefined ? r.result : (r.output !== undefined ? r.output : null),
                seq: r.seq ?? null,
                focusSeq: r.seq ?? null,
                stepKey: r.seq != null ? `s:${r.seq}` : null,
            })
        } else if (ev === 'action') {
            const isTask = r.verb === 'task'
            const verb = String(r.verb || 'action')
            const s = pushSpan('tools', tt('工具', 'Tools'), 'tools', 2, {
                kind: isTask ? 'task' : 'tool',
                skill: verb,
                verb,
                cls: isTask ? 'task open' : 'open',
                status: 'open',
                start: t,
                end: null,
                duration: null,
                title: isTask ? tt('任务', 'Task') : verb,
                subtitle: clip(r.goal || r.object || '', 72),
                input: r.args || (r.goal ? { goal: r.goal } : null),
                output: null,
                seq: r.seq ?? null,
                focusSeq: r.seq ?? null,
            })
            openActions.push(s)
        } else if (ev === 'outcome') {
            let i = openActions.length - 1
            while (i >= 0 && openActions[i].verb !== r.verb) i--
            const endState = r.end || 'done'
            const failed = endState === 'failed' || endState === 'refused'
            if (i >= 0) {
                const s = openActions.splice(i, 1)[0]
                s.end = t
                s.duration = Math.max(0, t - s.start)
                s.status = endState
                s.cls = r.verb === 'task' && endState === 'done' ? 'task' : endState
                s.run = r.run || s.run
                if (r.result !== undefined) s.output = r.result
                if (r.reason) s.error = failed ? String(r.reason) : ''
                if (r.run && !runs.includes(r.run)) runs.push(r.run)
            } else {
                const s = pushSpan('tools', tt('工具', 'Tools'), 'tools', 2, {
                    kind: r.verb === 'task' ? 'task' : 'tool',
                    skill: String(r.verb || 'action'),
                    verb: String(r.verb || 'action'),
                    cls: r.verb === 'task' && endState === 'done' ? 'task' : endState,
                    status: endState,
                    start: t,
                    end: t,
                    duration: 0,
                    title: String(r.verb || 'action'),
                    subtitle: clip(r.reason || r.summary || '', 72),
                    output: r.result !== undefined ? r.result : null,
                    error: failed ? String(r.reason || endState) : '',
                    run: r.run,
                    seq: r.seq ?? null,
                    focusSeq: r.seq ?? null,
                })
                if (s.run && !runs.includes(s.run)) runs.push(s.run)
            }
        }
    }

    // In-flight model request still running
    if (pendingReq && typeof pendingReq.time === 'number') {
        const end = Math.max(now, pendingReq.time)
        pushSpan('model', tt('模型', 'Model'), 'model', 1, {
            kind: 'model',
            cls: 'model open',
            status: 'open',
            start: pendingReq.time,
            end: null,
            liveEnd: end,
            duration: Math.max(0, end - pendingReq.time),
            model: pendingReq.model || '',
            role: pendingReq.role || 'main',
            title: pendingReq.model || tt('模型推理中', 'Model'),
            subtitle: tt('思考中…', 'Running…'),
            input: { model: pendingReq.model, role: pendingReq.role },
            seq: pendingReq.seq ?? null,
            focusSeq: pendingReq.seq ?? null,
        })
    }

    // Fill liveEnd for any still-open legacy actions
    for (const s of openActions) {
        s.liveEnd = Math.max(now, s.start)
        s.duration = Math.max(0, s.liveEnd - s.start)
    }

    // Append core /api/lanes child lanes if provided
    let extraOrder = 10
    for (const l of extraLanes) {
        if (!l || !Array.isArray(l.spans) || !l.spans.length) continue
        const lKey = `run:${l.id || l.label || extraOrder}`
        const lLabel = `↳ ${l.label || l.kind || 'task'}`
        const lKind = l.kind === 'model' ? 'model' : 'subtask'
        for (const sp of l.spans) {
            if (typeof sp.start !== 'number') continue
            const isErr = sp.status === 'error' || sp.status === 'failed'
            const spEnd = typeof sp.end === 'number' ? sp.end : null
            const liveEnd = spEnd ?? Math.max(now, sp.start)
            pushSpan(lKey, lLabel, lKind, extraOrder, {
                kind: lKind,
                cls: isErr ? 'failed' : (l.kind === 'model' ? 'model' : (spEnd == null ? 'task open' : 'task')),
                status: isErr ? 'failed' : (spEnd == null ? 'open' : 'done'),
                start: sp.start,
                end: spEnd,
                liveEnd,
                duration: Math.max(0, liveEnd - sp.start),
                title: sp.name || l.label || l.kind || tt('子任务', 'Subtask'),
                subtitle: sp.status && sp.status !== 'ok' ? String(sp.status) : '',
                output: sp,
                seq: sp.seq ?? null,
                focusSeq: sp.seq ?? null,
            })
        }
        extraOrder += 1
    }

    const lanes = [...lanesMap.values()].sort((a, b) => a.order - b.order)
    const times = []
    for (const s of spans) {
        if (typeof s.start === 'number') times.push(s.start)
        const e = s.end ?? s.liveEnd ?? s.start
        if (typeof e === 'number') times.push(e)
    }
    for (const m of marks) if (typeof m.time === 'number') times.push(m.time)

    const t1Raw = times.length ? Math.max(...times) : now
    const t0Raw = times.length ? Math.min(...times) : now - 60
    const t1 = Math.max(t1Raw, t0Raw + 1)

    // Sort spans chronologically for stable sequence projection
    spans.sort((a, b) => (a.start - b.start) || ((a.seq ?? 0) - (b.seq ?? 0)))

    return { lanes, spans, marks, turns, turnBoundaries, runs, t0: t0Raw, t1 }
}

// ── 2. Horizontal projection (Active idle-compressed | Sequence equal-width | Wall clock) ──

export function project(model, mode = 'active') {
    const spans = model.spans || []
    if (!spans.length) {
        return { mode, start: 0, end: 1, items: [], turnBoundaries: [], compressedGaps: [] }
    }

    if (mode === 'sequence') {
        const items = spans.map((s, idx) => ({
            span: s,
            pStart: idx,
            pEnd: idx + 1,
        }))
        const byTurn = new Map()
        for (const it of items) {
            if (it.span.turn > 0 && !byTurn.has(it.span.turn)) byTurn.set(it.span.turn, it.pStart)
        }
        const turnBoundaries = [...byTurn.entries()].map(([turn, pos]) => ({
            turn,
            pos,
            label: `T${turn}`,
        }))
        return { mode, start: 0, end: Math.max(1, items.length), items, turnBoundaries, compressedGaps: [] }
    }

    const compress = mode === 'active'
    const rawEnds = spans.map((s) => {
        const e = s.end ?? s.liveEnd ?? s.start
        // Give zero-duration instant events a tiny display footprint in timed modes
        return { span: s, start: s.start, end: Math.max(e, s.start) }
    })

    let removedIdle = 0
    let coveredUntil = null
    const compressedGaps = []
    const items = []
    const offsetBySpan = new Map()

    for (const entry of rawEnds) {
        if (compress && coveredUntil !== null && entry.start - coveredUntil > IDLE_GAP_SEC) {
            const rawGap = entry.start - coveredUntil
            const cut = rawGap - IDLE_COMPRESS_KEEP
            const gapPos = coveredUntil - removedIdle + IDLE_COMPRESS_KEEP / 2
            compressedGaps.push({ pos: gapPos, seconds: rawGap })
            removedIdle += cut
        }
        offsetBySpan.set(entry.span.id, removedIdle)
        const pStart = entry.start - removedIdle
        const pEnd = entry.end - removedIdle
        items.push({ span: entry.span, pStart, pEnd })
        coveredUntil = coveredUntil === null ? entry.end : Math.max(coveredUntil, entry.end)
    }

    const pMin = Math.min(...items.map((x) => x.pStart))
    const pMax = Math.max(...items.map((x) => x.pEnd), pMin + 0.5)

    // Project turn boundaries using the first span of each turn
    const turnBoundaries = []
    const seenTurn = new Set()
    for (const it of items) {
        if (it.span.turn > 0 && !seenTurn.has(it.span.turn)) {
            seenTurn.add(it.span.turn)
            turnBoundaries.push({ turn: it.span.turn, pos: it.pStart, label: `T${it.span.turn}` })
        }
    }

    return {
        mode,
        start: pMin,
        end: pMax,
        items,
        turnBoundaries,
        compressedGaps,
    }
}

// ── 3. Search & Summary Metrics ──

export function matchesSearch(span, rawQuery) {
    const q = String(rawQuery || '').trim().toLowerCase()
    if (!q) return true
    const hay = [
        span.title,
        span.subtitle,
        span.skill,
        span.model,
        span.role,
        span.kind,
        span.error,
        span.preview,
        typeof span.input === 'string' ? span.input : (span.input ? JSON.stringify(span.input).slice(0, 400) : ''),
    ].filter(Boolean).join(' ').toLowerCase()
    return hay.includes(q)
}

export function summarize(spans) {
    let modelSec = 0, modelCount = 0
    let toolSec = 0, toolCount = 0
    let eventCount = 0, failedCount = 0, openCount = 0
    let inputTokens = 0, outputTokens = 0, cacheTokens = 0
    const intervals = []

    for (const s of spans) {
        const dur = typeof s.duration === 'number' && Number.isFinite(s.duration) ? s.duration : 0
        if (s.status === 'failed' || s.status === 'refused') failedCount += 1
        if (s.status === 'open') openCount += 1
        if (s.laneKind === 'model') {
            modelCount += 1
            modelSec += dur
            if (s.usage) {
                inputTokens += s.usage.input || 0
                outputTokens += s.usage.output || 0
                cacheTokens += s.usage.cacheRead || 0
            }
        } else if (s.laneKind === 'tools' || s.laneKind === 'subtask') {
            toolCount += 1
            toolSec += dur
        } else {
            eventCount += 1
        }
        const e = s.end ?? s.liveEnd ?? s.start
        if (typeof s.start === 'number' && typeof e === 'number' && e > s.start) {
            intervals.push([s.start, e])
        }
    }

    // Union active duration (avoids double-counting overlapping model & tool intervals)
    intervals.sort((a, b) => a[0] - b[0])
    let activeSec = 0
    let curS = null, curE = null
    for (const [a, b] of intervals) {
        if (curS === null) { curS = a; curE = b }
        else if (a <= curE) curE = Math.max(curE, b)
        else { activeSec += curE - curS; curS = a; curE = b }
    }
    if (curS !== null) activeSec += curE - curS

    const workSum = modelSec + toolSec
    const modelShare = workSum > 0 ? Math.round((modelSec / workSum) * 100) : 0
    const toolShare = workSum > 0 ? Math.max(0, 100 - modelShare) : 0

    return {
        count: spans.length,
        activeSec,
        modelSec,
        modelCount,
        toolSec,
        toolCount,
        eventCount,
        failedCount,
        openCount,
        inputTokens,
        outputTokens,
        cacheTokens,
        modelShare,
        toolShare,
    }
}

// ── 4. Async /api/lanes loader with generation guard ──

async function fetchRunLanes(run) {
    const snap = await get('/api/lanes', { run })
    if (!snap || !Array.isArray(snap.lanes)) return []
    return snap.lanes.filter((l) => (l.spans || []).length)
}

const generations = new WeakMap()
const panelStates = new WeakMap()

function nextGeneration(host) {
    const gen = (generations.get(host) || 0) + 1
    generations.set(host, gen)
    return gen
}

export function cancel(host) {
    if (!host) return
    nextGeneration(host)
}

function getState(host) {
    let st = panelStates.get(host)
    if (!st) {
        st = {
            chatKey: '',
            mode: 'active',
            errorsOnly: false,
            query: '',
            zoom: null, // { start, end } in current projection domain
            selectedId: null,
            inspectorTab: 'overview',
            turnOrder: 'desc',
            turnOverrides: new Map(), // turn -> true (expanded) | false (collapsed)
            wired: false,
            records: [],
            extraLanes: [],
            model: null,
            proj: null,
            onFocusRecord: null,
        }
        panelStates.set(host, st)
    }
    return st
}

// ── 5. Interactive Trajectory Panel Rendering ──

function laneGlyph(span) {
    if (span.status === 'failed') return '<span class="tl-st is-err">×</span>'
    if (span.status === 'refused') return '<span class="tl-st is-warn">⊘</span>'
    if (span.status === 'open') return '<span class="tl-st is-open">…</span>'
    if (span.kind === 'user') return '<span class="tl-st is-user">●</span>'
    if (span.kind === 'reaction') return '<span class="tl-st is-react">↳</span>'
    if (span.kind === 'learned') return '<span class="tl-st is-learn">＋</span>'
    if (span.kind === 'checkpoint') return '<span class="tl-st is-dim">◆</span>'
    return '<span class="tl-st is-ok">✓</span>'
}

function renderInspector(span, st) {
    if (!span) return ''
    const hasInput = span.input !== null && span.input !== undefined && span.input !== ''
    const hasOutput = (span.output !== null && span.output !== undefined && span.output !== '') || !!span.error
    let tab = st.inspectorTab || 'overview'
    if (tab === 'input' && !hasInput) tab = 'overview'
    if (tab === 'output' && !hasOutput) tab = 'overview'

    const statusLabel = {
        done: tt('完成', 'Done'),
        failed: tt('失败', 'Failed'),
        refused: tt('已拒绝', 'Refused'),
        open: tt('运行中', 'Running'),
        cancelled: tt('已取消', 'Cancelled'),
    }[span.status] || span.status || ''

    const durText = span.duration > 0 ? formatDuration(span.duration) : (span.point ? tt('瞬时', 'Instant') : '0ms')
    const timeText = span.end && span.end > span.start
        ? `${formatClock(span.start)} → ${formatClock(span.end)}`
        : formatClock(span.start)

    const chips = [
        span.turn > 0 ? `T${span.turn}` : tt('自治', 'Auto'),
        span.laneLabel,
        durText,
        timeText,
    ]
    if (span.ttft != null) {
        const decode = Math.max(0, (span.duration || 0) - span.ttft)
        chips.push(`TTFT ${formatDuration(span.ttft)} · Dec ${formatDuration(decode)}`)
    }
    if (span.usage) {
        const tok = `${formatTokens(span.usage.input)} in · ${formatTokens(span.usage.output)} out`
        chips.push(span.usage.cacheRead ? `${tok} · ${formatTokens(span.usage.cacheRead)} cache` : tok)
    }

    let bodyHtml = ''
    if (tab === 'input') {
        bodyHtml = `<pre class="tl-pre">${esc(prettyJson(span.input))}</pre>`
    } else if (tab === 'output') {
        const errBlock = span.error ? `<pre class="tl-pre is-err">${esc(span.error)}</pre>` : ''
        const outBlock = (span.output !== null && span.output !== undefined && span.output !== '')
            ? `<pre class="tl-pre">${esc(prettyJson(span.output))}</pre>` : ''
        bodyHtml = `${errBlock}${outBlock}`
    } else {
        const rows = []
        if (span.model) rows.push([tt('模型', 'Model'), span.model])
        if (span.role && span.role !== 'main') rows.push([tt('角色', 'Role'), span.role])
        if (span.skill) rows.push([tt('工具', 'Tool'), span.skill])
        if (span.subtitle) rows.push([tt('摘要', 'Summary'), span.subtitle])
        const kvHtml = rows.length
            ? `<div class="tl-kv">${rows.map(([k, v]) => `<div><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join('')}</div>`
            : ''
        const errBlock = span.error ? `<pre class="tl-pre is-err">${esc(span.error)}</pre>` : ''
        const prevBlock = !span.error && span.preview
            ? `<pre class="tl-pre">${esc(span.preview.slice(0, 1200))}</pre>` : ''
        const quickIn = !prevBlock && !errBlock && hasInput
            ? `<pre class="tl-pre">${esc(prettyJson(span.input).slice(0, 1200))}</pre>` : ''
        bodyHtml = `${kvHtml}${errBlock}${prevBlock}${quickIn}`
    }

    const canJump = span.focusSeq != null && typeof st.onFocusRecord === 'function'
    const copyPayload = tab === 'input'
        ? prettyJson(span.input)
        : (tab === 'output' ? (span.error || prettyJson(span.output)) : (span.preview || span.error || prettyJson(span.output || span.input)))

    return `<section class="tl-insp" aria-label="${tt('步骤详情', 'Record inspector')}">
        <div class="tl-insp-h">
            ${laneGlyph(span)}
            <b class="tl-insp-title" title="${esc(span.title)}">${esc(span.title)}</b>
            <span class="tl-pill is-${esc(span.status || 'done')}">${esc(statusLabel)}</span>
            <span class="grow"></span>
            ${canJump ? `<button type="button" class="tl-btn" data-tl-jump="${esc(String(span.focusSeq))}" data-tl-step="${esc(span.stepKey || '')}">${icon('right', 12)}<span>${tt('定位', 'Jump')}</span></button>` : ''}
            ${copyPayload ? `<button type="button" class="tl-ic-btn" data-tl-copy="1" data-tip="${tt('复制', 'Copy')}" aria-label="${tt('复制', 'Copy')}">${icon('copy', 12)}</button>` : ''}
            <button type="button" class="tl-ic-btn" data-tl-close-insp="1" data-tip="${tt('关闭', 'Close')}" aria-label="${tt('关闭', 'Close')}">${icon('close', 12)}</button>
        </div>
        <div class="tl-insp-meta">${chips.filter(Boolean).map((c) => `<span>${esc(c)}</span>`).join('')}</div>
        <div class="tl-insp-tabs">
            <button type="button" class="tl-tab${tab === 'overview' ? ' on' : ''}" data-tl-tab="overview">${tt('概览', 'Overview')}</button>
            ${hasInput ? `<button type="button" class="tl-tab${tab === 'input' ? ' on' : ''}" data-tl-tab="input">${tt('输入', 'Input')}</button>` : ''}
            ${hasOutput ? `<button type="button" class="tl-tab${tab === 'output' ? ' on' : ''}" data-tl-tab="output">${tt('输出', 'Output')}</button>` : ''}
        </div>
        <div class="tl-insp-body">${bodyHtml || `<div class="tl-empty-sm">${tt('无更多详情', 'No details')}</div>`}</div>
    </section>`
}

export function orderTurnGroups(entries, order = 'desc') {
    const sorted = [...entries].sort((a, b) => (order === 'asc' ? a[0] - b[0] : b[0] - a[0]))
    return sorted
}

export function isTurnCollapsed(tNum, latestTurn, overrides, { forceExpand = false } = {}) {
    if (overrides && overrides.has(tNum)) return !overrides.get(tNum)
    if (forceExpand) return false
    return latestTurn !== null && tNum !== latestTurn
}

function renderPanelView(host, st) {
    const model = st.model
    if (!model || (!model.spans.length && !model.marks.length)) {
        host.innerHTML = `<div class="tl-panel"><div class="tl-empty">${tt('这段时间没有事在跑', 'No activity in this chat yet')}</div></div>`
        return
    }

    const proj = project(model, st.mode)
    st.proj = proj

    const domStart = st.zoom ? Math.max(proj.start, st.zoom.start) : proj.start
    const domEnd = st.zoom ? Math.min(proj.end, st.zoom.end) : proj.end
    const domSpan = Math.max(0.001, domEnd - domStart)
    const pct = (v) => Math.max(0, Math.min(100, ((v - domStart) / domSpan) * 100))

    // Items inside current zoom window
    const inZoom = proj.items.filter((it) => it.pEnd >= domStart && it.pStart <= domEnd)
    const zoomedSpans = inZoom.map((it) => it.span)
    const stats = summarize(zoomedSpans)
    const allStats = summarize(model.spans)

    const hasQuery = Boolean(st.query && st.query.trim())
    const matchedIds = hasQuery ? new Set(model.spans.filter((s) => matchesSearch(s, st.query)).map((s) => s.id)) : null

    // Filter ledger rows by zoom, errorsOnly, and search query
    const visibleItems = inZoom.filter(({ span }) => {
        if (st.errorsOnly && span.status !== 'failed' && span.status !== 'refused') return false
        if (matchedIds && !matchedIds.has(span.id)) return false
        return true
    })

    // Build mode switcher + toolbar
    const modeBtn = (id, zh, en) => `<button type="button" class="tl-seg${st.mode === id ? ' on' : ''}" data-tl-mode="${id}" aria-pressed="${st.mode === id}">${tt(zh, en)}</button>`
    const toolbarHtml = `<div class="tl-toolbar">
        <div class="tl-segs" role="group" aria-label="${tt('时间轴模式', 'Timeline scale')}">
            ${modeBtn('active', '耗时', 'Active')}
            ${modeBtn('sequence', '序列', 'Sequence')}
            ${modeBtn('wall', '墙钟', 'Wall')}
        </div>
        <button type="button" class="tl-chip${st.errorsOnly ? ' on' : ''}${allStats.failedCount ? ' has-err' : ''}" data-tl-errors="1" aria-pressed="${st.errorsOnly}">
            <span>${tt('失败', 'Errors')}</span>${allStats.failedCount ? `<b>${allStats.failedCount}</b>` : ''}
        </button>
        <button type="button" class="tl-chip" data-tl-order="1" aria-pressed="${st.turnOrder === 'asc'}" data-tip="${st.turnOrder === 'desc' ? tt('最新轮次在前', 'Newest turn first') : tt('最早轮次在前', 'Oldest turn first')}">
            ${icon(st.turnOrder === 'desc' ? 'down' : 'up', 12)}<span>${st.turnOrder === 'desc' ? tt('最新', 'Newest') : tt('最早', 'Oldest')}</span>
        </button>
        ${st.zoom ? `<button type="button" class="tl-chip on" data-tl-reset-zoom="1">${tt('重置缩放', 'Reset zoom')}</button>` : ''}
        <label class="tl-search">
            ${icon('search', 12)}
            <input type="text" value="${esc(st.query)}" placeholder="${tt('筛选工具、模型、参数…', 'Filter tools, model, args…')}" aria-label="${tt('筛选轨迹', 'Filter trajectory')}" data-tl-search="1">
            ${hasQuery ? `<button type="button" class="tl-search-x" data-tl-clear-search="1" aria-label="${tt('清除', 'Clear')}">${icon('close', 11)}</button>` : ''}
        </label>
    </div>`

    // Dense metrics bar
    const tokSummary = (stats.inputTokens || stats.outputTokens)
        ? `<span><b>${formatTokens(stats.inputTokens)}/${formatTokens(stats.outputTokens)}</b> tok</span>`
        : ''
    const metricsHtml = `<div class="tl-metrics">
        <span>${tt('活跃', 'Active')} <b>${esc(formatDuration(stats.activeSec) || '0ms')}</b></span>
        <span class="tl-m-model">${tt('模型', 'Model')} <b>${esc(formatDuration(stats.modelSec) || '0ms')}</b><em>${stats.modelShare}%</em></span>
        <span class="tl-m-tool">${tt('工具', 'Tools')} <b>${esc(formatDuration(stats.toolSec) || '0ms')}</b><em>${stats.toolShare}%</em></span>
        <span><b>${stats.count}</b> ${tt('步', 'items')}</span>
        ${tokSummary}
        ${stats.failedCount ? `<span class="tl-m-err"><b>${stats.failedCount}</b> ${tt('失败', 'failed')}</span>` : ''}
    </div>`

    // Overview lanes (Chrome DevTools Network / DSH Trajectory style)
    const projById = new Map(proj.items.map((it) => [it.span.id, it]))
    const turnLinesHtml = proj.turnBoundaries
        .filter((b) => b.pos >= domStart && b.pos <= domEnd)
        .map((b) => `<i class="tl-turn-line" style="left:${pct(b.pos)}%"><b>${esc(b.label)}</b></i>`)
        .join('')

    const gapLinesHtml = st.mode === 'active'
        ? proj.compressedGaps
            .filter((g) => g.pos >= domStart && g.pos <= domEnd)
            .map((g) => `<i class="tl-gap-cut" style="left:${pct(g.pos)}%" title="${esc(tt(`已压缩空闲 ${formatDuration(g.seconds)}`, `Elided ${formatDuration(g.seconds)} idle`))}"></i>`)
            .join('')
        : ''

    const lanesHtml = model.lanes.map((lane) => {
        const bars = lane.spans.map((s) => {
            const it = projById.get(s.id)
            if (!it || it.pEnd < domStart || it.pStart > domEnd) return ''
            const left = pct(Math.max(domStart, it.pStart))
            const right = pct(Math.min(domEnd, it.pEnd))
            const rawW = right - left
            const isPoint = s.point || (st.mode !== 'sequence' && s.duration === 0)
            const w = isPoint ? 0 : Math.max(0.45, rawW)
            const isSel = st.selectedId === s.id
            const dimByFilter = (st.errorsOnly && s.status !== 'failed' && s.status !== 'refused')
                || (matchedIds !== null && !matchedIds.has(s.id))
            const ttftStyle = (s.ttft != null && s.duration > 0)
                ? `;--tl-ttft:${Math.min(100, Math.max(0, (s.ttft / s.duration) * 100)).toFixed(1)}%` : ''
            const cls = [
                isPoint ? 'tl-dot' : 'tl-bar',
                s.cls || 'done',
                isSel ? 'is-selected' : '',
                dimByFilter ? 'is-dim' : '',
                matchedIds !== null && matchedIds.has(s.id) ? 'is-match' : '',
                s.ttft != null && s.duration > 0 ? 'has-ttft' : '',
            ].filter(Boolean).join(' ')
            const style = isPoint ? `left:${left}%` : `left:${left}%;width:${w}%${ttftStyle}`
            return `<button type="button" class="${cls}" data-tl-span="${esc(s.id)}" style="${style}" aria-label="${esc(`${s.title} ${formatDuration(s.duration || 0)}`)}"></button>`
        }).join('')
        return `<div class="tl-lane">
            <span class="tl-lane-lbl" title="${esc(lane.label)}">${esc(lane.label)}</span>
            <div class="tl-lane-track">${bars}</div>
        </div>`
    }).join('')

    // Axis labels
    let axisLeft = '', axisMid = '', axisRight = ''
    if (st.mode === 'sequence') {
        axisLeft = `#${Math.floor(domStart) + 1}`
        axisMid = `#${Math.floor(domStart + domSpan / 2) + 1}`
        axisRight = `#${Math.max(1, Math.ceil(domEnd))}`
    } else if (st.mode === 'active') {
        const fmtAxis = (sec) => (sec <= 0.001 ? '0s' : formatDuration(sec))
        axisLeft = fmtAxis(Math.max(0, domStart - proj.start))
        axisMid = fmtAxis(Math.max(0, domStart + domSpan / 2 - proj.start))
        axisRight = fmtAxis(Math.max(0, domEnd - proj.start))
    } else {
        axisLeft = formatClock(domStart)
        axisMid = formatClock(domStart + domSpan / 2)
        axisRight = formatClock(domEnd)
    }

    const overviewHtml = `<div class="tl-overview">
        <div class="tl-plot" data-tl-plot="1" tabindex="0" aria-label="${tt('拖拽框选缩放，双击复位', 'Drag to zoom, double-click to reset')}">
            <div class="tl-overlay-layer">
                ${turnLinesHtml}
                ${gapLinesHtml}
                <div class="tl-hover-line" hidden></div>
                <div class="tl-brush" hidden></div>
            </div>
            ${lanesHtml}
        </div>
        <div class="tl-axis">
            <span></span>
            <div><span>${esc(axisLeft)}</span><span>${esc(axisMid)}</span><span>${esc(axisRight)}</span></div>
        </div>
        <div class="tl-tip" hidden></div>
    </div>`

    // Turn-grouped Ledger
    const byTurn = new Map()
    for (const it of visibleItems) {
        const tNum = it.span.turn
        if (!byTurn.has(tNum)) byTurn.set(tNum, [])
        byTurn.get(tNum).push(it.span)
    }
    const turnMeta = new Map(model.turns.map((x) => [x.turn, x]))
    const orderedTurns = orderTurnGroups(byTurn.entries(), st.turnOrder)
    const latestTurn = byTurn.size ? Math.max(...byTurn.keys()) : null
    const forceExpand = Boolean(st.errorsOnly || hasQuery || st.zoom)
    const ledgerGroups = orderedTurns.map(([tNum, list]) => {
        const meta = turnMeta.get(tNum)
        const collapsed = isTurnCollapsed(tNum, latestTurn, st.turnOverrides, { forceExpand })
        const tStats = summarize(list)
        const tHeadTitle = tNum > 0
            ? `T${tNum}${meta && meta.title ? ` · ${meta.title}` : ''}`
            : tt('自治活动', 'Autonomous')
        const renderRowMain = (s) => {
            const d = s.stepDesc
            if (d && (d.category === 'read' || d.category === 'write')) {
                let metaHtml = ''
                if (d.added !== null || d.removed !== null) {
                    const parts = []
                    if (d.added !== null) parts.push(`<span class="ts-add">+${d.added}</span>`)
                    if (d.removed !== null) parts.push(`<span class="ts-del">-${d.removed}</span>`)
                    metaHtml = `<span class="ts-diff-stat">${parts.join(' ')}</span>`
                } else if (d.meta) {
                    metaHtml = `<span class="ts-meta">${esc(d.meta)}</span>`
                }
                return `<span class="tl-lrow-main">`
                    + `<b class="tl-lrow-t">${esc(d.verb)}</b>`
                    + `${d.badgeHtml}<span class="tl-lrow-file">${esc(d.target)}</span>${metaHtml}`
                    + `</span>`
            }
            if (d && d.category === 'run') {
                const exitHtml = d.exitCode !== null && d.exitCode !== 0
                    ? `<span class="ts-exit err">exit ${esc(String(d.exitCode))}</span>`
                    : ''
                return `<span class="tl-lrow-main">`
                    + `<b class="tl-lrow-t">${esc(d.verb)}</b>`
                    + `<code class="ts-cmd-prev">${esc(d.target)}</code>${exitHtml}`
                    + `</span>`
            }
            return `<span class="tl-lrow-main">`
                + `<b class="tl-lrow-t">${esc(s.title)}</b>`
                + `${s.subtitle ? `<span class="tl-lrow-sub">${esc(s.subtitle)}</span>` : ''}`
                + `</span>`
        }
        const rowsHtml = collapsed ? '' : list.map((s) => {
            const isSel = st.selectedId === s.id
            const tok = s.usage ? `${formatTokens(s.usage.input)}/${formatTokens(s.usage.output)}` : ''
            const dur = s.duration > 0 ? formatDuration(s.duration) : ''
            const canJump = s.focusSeq != null && typeof st.onFocusRecord === 'function'
            return `<div class="tl-lrow${isSel ? ' is-selected' : ''}${s.status === 'failed' ? ' is-err' : ''}" data-tl-row="${esc(s.id)}">
                <i class="tl-lane-pill ${esc(s.cls || s.laneKind)}"></i>
                ${laneGlyph(s)}
                ${renderRowMain(s)}
                ${tok ? `<span class="tl-lrow-tok">${esc(tok)}</span>` : ''}
                ${dur ? `<span class="tl-lrow-dur">${esc(dur)}</span>` : ''}
                ${canJump ? `<button type="button" class="tl-lrow-jump" data-tl-jump="${esc(String(s.focusSeq))}" data-tl-step="${esc(s.stepKey || '')}" data-tip="${tt('在对话中定位', 'Jump in chat')}" aria-label="${tt('在对话中定位', 'Jump in chat')}">${icon('right', 11)}</button>` : ''}
            </div>`
        }).join('')
        return `<div class="tl-tgroup${collapsed ? ' is-collapsed' : ''}">
            <button type="button" class="tl-thead" data-tl-turn="${tNum}">
                <span class="tl-chev">${collapsed ? '▸' : '▾'}</span>
                <span class="tl-thead-t">${esc(tHeadTitle)}</span>
                <span class="tl-thead-m">${list.length} · ${esc(formatDuration(tStats.activeSec) || '0ms')}${tStats.failedCount ? ` · <em class="is-err">${tStats.failedCount}×</em>` : ''}</span>
            </button>
            ${collapsed ? '' : `<div class="tl-tlist">${rowsHtml}</div>`}
        </div>`
    }).join('')

    const ledgerHtml = `<div class="tl-ledger">${ledgerGroups || `<div class="tl-empty-sm">${tt('没有匹配的记录', 'No matching items')}</div>`}</div>`

    const selectedSpan = st.selectedId ? model.spans.find((s) => s.id === st.selectedId) : null
    const inspHtml = renderInspector(selectedSpan, st)

    // Preserve search focus & ledger scroll across live refreshes
    const prevLedger = host.querySelector('.tl-ledger')
    const prevScroll = prevLedger ? prevLedger.scrollTop : 0
    const activeSearch = typeof document !== 'undefined' && document.activeElement && document.activeElement.dataset && document.activeElement.dataset.tlSearch === '1'
    const selPos = activeSearch ? document.activeElement.selectionStart : null

    host.innerHTML = `<div class="tl-panel">${toolbarHtml}${metricsHtml}${overviewHtml}${ledgerHtml}${inspHtml}</div>`

    const nextLedger = host.querySelector('.tl-ledger')
    if (nextLedger && prevScroll) nextLedger.scrollTop = prevScroll
    if (activeSearch) {
        const inp = host.querySelector('[data-tl-search="1"]')
        if (inp) {
            inp.focus()
            if (selPos != null && typeof inp.setSelectionRange === 'function') inp.setSelectionRange(selPos, selPos)
        }
    }
    wirePanelEvents(host, st)
}

function wirePanelEvents(host, st) {
    if (st.wired || typeof host.addEventListener !== 'function') return
    st.wired = true

    const findSpan = (id) => (st.model && st.model.spans ? st.model.spans.find((s) => s.id === id) : null)

    host.addEventListener('click', (e) => {
        const target = e.target
        if (!target || typeof target.closest !== 'function') return

        const jumpBtn = target.closest('[data-tl-jump]')
        if (jumpBtn) {
            e.stopPropagation()
            const seq = jumpBtn.dataset.tlJump
            const stepKey = jumpBtn.dataset.tlStep || ''
            if (typeof st.onFocusRecord === 'function') st.onFocusRecord(seq, stepKey)
            return
        }
        const modeBtn = target.closest('[data-tl-mode]')
        if (modeBtn) {
            const nextMode = modeBtn.dataset.tlMode
            if (nextMode && nextMode !== st.mode) {
                st.mode = nextMode
                st.zoom = null
                renderPanelView(host, st)
            }
            return
        }
        if (target.closest('[data-tl-errors]')) {
            st.errorsOnly = !st.errorsOnly
            renderPanelView(host, st)
            return
        }
        if (target.closest('[data-tl-order]')) {
            st.turnOrder = st.turnOrder === 'desc' ? 'asc' : 'desc'
            const prev = host.querySelector('.tl-ledger')
            if (prev) prev.scrollTop = 0
            renderPanelView(host, st)
            return
        }
        if (target.closest('[data-tl-reset-zoom]')) {
            st.zoom = null
            renderPanelView(host, st)
            return
        }
        if (target.closest('[data-tl-clear-search]')) {
            st.query = ''
            renderPanelView(host, st)
            return
        }
        const turnBtn = target.closest('[data-tl-turn]')
        if (turnBtn) {
            const tNum = Number(turnBtn.dataset.tlTurn)
            const group = turnBtn.closest('.tl-tgroup')
            const wasCollapsed = Boolean(group && group.classList.contains('is-collapsed'))
            st.turnOverrides.set(tNum, wasCollapsed)
            renderPanelView(host, st)
            return
        }
        const tabBtn = target.closest('[data-tl-tab]')
        if (tabBtn) {
            st.inspectorTab = tabBtn.dataset.tlTab
            renderPanelView(host, st)
            return
        }
        if (target.closest('[data-tl-close-insp]')) {
            st.selectedId = null
            renderPanelView(host, st)
            return
        }
        if (target.closest('[data-tl-copy]')) {
            const sp = findSpan(st.selectedId)
            if (sp) {
                const txt = st.inspectorTab === 'input'
                    ? prettyJson(sp.input)
                    : (st.inspectorTab === 'output' ? (sp.error || prettyJson(sp.output)) : (sp.preview || sp.error || prettyJson(sp.output || sp.input)))
                copy(txt, tt('已复制', 'Copied'))
            }
            return
        }
        const spanBtn = target.closest('[data-tl-span]')
        if (spanBtn) {
            const id = spanBtn.dataset.tlSpan
            const nextSel = st.selectedId === id ? null : id
            st.selectedId = nextSel
            if (nextSel) {
                const sp = findSpan(nextSel)
                if (sp && sp.turn != null) st.turnOverrides.set(sp.turn, true)
            }
            renderPanelView(host, st)
            const row = host.querySelector(`[data-tl-row="${CSS && CSS.escape ? CSS.escape(id) : id}"]`)
            if (row && typeof row.scrollIntoView === 'function') row.scrollIntoView({ block: 'nearest' })
            return
        }
        const rowEl = target.closest('[data-tl-row]')
        if (rowEl) {
            const id = rowEl.dataset.tlRow
            st.selectedId = st.selectedId === id ? null : id
            renderPanelView(host, st)
        }
    })

    host.addEventListener('dblclick', (e) => {
        const target = e.target
        if (!target || typeof target.closest !== 'function') return
        const spanBtn = target.closest('[data-tl-span]')
        if (spanBtn) {
            const sp = findSpan(spanBtn.dataset.tlSpan)
            if (sp && sp.focusSeq != null && typeof st.onFocusRecord === 'function') {
                st.onFocusRecord(sp.focusSeq, sp.stepKey || '')
            }
            return
        }
        if (target.closest('[data-tl-plot]') && st.zoom) {
            st.zoom = null
            renderPanelView(host, st)
        }
    })

    host.addEventListener('input', (e) => {
        if (e.target && e.target.dataset && e.target.dataset.tlSearch === '1') {
            st.query = e.target.value
            renderPanelView(host, st)
        }
    })

    host.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            if (st.zoom) { st.zoom = null; renderPanelView(host, st); e.preventDefault() }
            else if (st.selectedId) { st.selectedId = null; renderPanelView(host, st); e.preventDefault() }
        }
    })

    // Pointer hover crosshair, tooltip & drag brush-to-zoom on overview tracks
    let drag = null

    const trackRectOf = () => {
        const tr = host.querySelector('.tl-lane-track')
        return tr ? tr.getBoundingClientRect() : null
    }

    const showTooltip = (span, clientX, clientY) => {
        const tip = host.querySelector('.tl-tip')
        const ov = host.querySelector('.tl-overview')
        if (!tip || !ov) return
        if (!span) { tip.hidden = true; return }
        const tok = span.usage ? ` · ${formatTokens(span.usage.input)}/${formatTokens(span.usage.output)} tok` : ''
        const dur = span.duration > 0 ? formatDuration(span.duration) : (span.point ? tt('瞬时', 'instant') : '0ms')
        tip.innerHTML = `<div class="tl-tip-h"><b>${esc(span.title)}</b><span>${esc(dur)}</span></div>`
            + (span.subtitle ? `<div class="tl-tip-s">${esc(span.subtitle)}</div>` : '')
            + `<div class="tl-tip-m">T${span.turn} · ${esc(formatClock(span.start))}${esc(tok)}${span.status === 'failed' ? ` · ${tt('失败', 'Failed')}` : ''}</div>`
        tip.hidden = false
        const ovRect = ov.getBoundingClientRect()
        const left = Math.min(Math.max(8, clientX - ovRect.left + 10), Math.max(8, ovRect.width - 230))
        const top = Math.max(6, clientY - ovRect.top + 14)
        tip.style.left = `${left}px`
        tip.style.top = `${top}px`
    }

    host.addEventListener('pointerdown', (e) => {
        if (e.button !== 0) return
        const plot = e.target && e.target.closest && e.target.closest('[data-tl-plot]')
        if (!plot) return
        const rect = trackRectOf()
        if (!rect || rect.width <= 0) return
        if (e.clientX < rect.left || e.clientX > rect.right) return
        drag = { startX: e.clientX, curX: e.clientX, moved: false, rect }
    })

    host.addEventListener('pointermove', (e) => {
        const rect = drag ? drag.rect : trackRectOf()
        const hoverLine = host.querySelector('.tl-hover-line')
        if (drag) {
            drag.curX = e.clientX
            if (Math.abs(drag.curX - drag.startX) >= MIN_DRAG_PX) drag.moved = true
            if (drag.moved) {
                const brush = host.querySelector('.tl-brush')
                if (brush && rect.width > 0) {
                    const f1 = Math.max(0, Math.min(1, (drag.startX - rect.left) / rect.width))
                    const f2 = Math.max(0, Math.min(1, (drag.curX - rect.left) / rect.width))
                    const a = Math.min(f1, f2), b = Math.max(f1, f2)
                    brush.hidden = false
                    brush.style.left = `${a * 100}%`
                    brush.style.width = `${Math.max(0.5, (b - a) * 100)}%`
                }
                showTooltip(null)
            }
            return
        }
        const plot = e.target && e.target.closest && e.target.closest('[data-tl-plot]')
        if (!plot || !rect || rect.width <= 0) {
            if (hoverLine) hoverLine.hidden = true
            showTooltip(null)
            return
        }
        const frac = (e.clientX - rect.left) / rect.width
        if (hoverLine) {
            if (frac >= 0 && frac <= 1) {
                hoverLine.hidden = false
                hoverLine.style.left = `${frac * 100}%`
            } else {
                hoverLine.hidden = true
            }
        }
        const spanBtn = e.target.closest && e.target.closest('[data-tl-span]')
        showTooltip(spanBtn ? findSpan(spanBtn.dataset.tlSpan) : null, e.clientX, e.clientY)
    })

    const finishDrag = () => {
        if (!drag) return
        const d = drag
        drag = null
        const brush = host.querySelector('.tl-brush')
        if (brush) brush.hidden = true
        if (!d.moved || !st.proj || d.rect.width <= 0) return
        const f1 = Math.max(0, Math.min(1, (d.startX - d.rect.left) / d.rect.width))
        const f2 = Math.max(0, Math.min(1, (d.curX - d.rect.left) / d.rect.width))
        const a = Math.min(f1, f2), b = Math.max(f1, f2)
        if (b - a < 0.015) return
        const baseStart = st.zoom ? st.zoom.start : st.proj.start
        const baseEnd = st.zoom ? st.zoom.end : st.proj.end
        const span = baseEnd - baseStart
        st.zoom = { start: baseStart + a * span, end: baseStart + b * span }
        renderPanelView(host, st)
    }

    host.addEventListener('pointerup', finishDrag)
    host.addEventListener('pointercancel', finishDrag)
    host.addEventListener('pointerleave', () => {
        const hoverLine = host.querySelector('.tl-hover-line')
        if (hoverLine) hoverLine.hidden = true
        showTooltip(null)
    })
}

// ── 6. Public draw() entry point (async /api/lanes aware + stale-generation safe) ──

export async function draw(host, records, { isCurrent, chatKey = '', onFocusRecord = null } = {}) {
    if (!host) return false
    const gen = nextGeneration(host)
    const current = () => generations.get(host) === gen && host.isConnected !== false && (!isCurrent || isCurrent())
    if (!current()) return false

    const st = getState(host)
    if (chatKey && st.chatKey !== chatKey) {
        st.chatKey = chatKey
        st.zoom = null
        st.selectedId = null
        st.query = ''
        st.errorsOnly = false
        st.turnOverrides = new Map()
        st.extraLanes = []
    }
    st.records = Array.isArray(records) ? records : []
    st.onFocusRecord = onFocusRecord

    const baseModel = fold(st.records)
    const runs = baseModel.runs.slice(-1)
    let extraLanes = []
    for (const runId of runs) {
        const lanes = await fetchRunLanes(runId)
        if (!current()) return false
        extraLanes.push(...lanes)
    }
    if (!current()) return false

    st.extraLanes = extraLanes
    st.model = extraLanes.length ? fold(st.records, Date.now() / 1000, extraLanes) : baseModel
    renderPanelView(host, st)
    return true
}
