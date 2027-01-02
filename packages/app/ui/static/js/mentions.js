// Shared @mention trigger matching and inline highlighting helpers (used by Talk).
const MENTION_TRIGGER_RE = /(?:^|[\s(\[「（，、。！？:：])@([A-Za-z0-9_\-\u4e00-\u9fff]*)$/
const MENTION_INLINE_RE = /(^|[\s(\[「（，、。！？:：>])(@[A-Za-z0-9_\-\u4e00-\u9fff]{1,48})/g

export function matchMentionTrigger(value, cursor) {
    const text = String(value || '')
    const pos = typeof cursor === 'number' && cursor >= 0 ? Math.min(cursor, text.length) : text.length
    const before = text.slice(0, pos)
    const m = before.match(MENTION_TRIGGER_RE)
    if (!m) return null
    const query = m[1] || ''
    return { start: pos - query.length - 1, end: pos, query }
}

export function highlightMentionsHtml(html) {
    // Highlight @mentions in rendered markdown text nodes only (never inside HTML tags or <code>/<pre>).
    const parts = String(html || '').split(/(<pre[\s\S]*?<\/pre>|<code[\s\S]*?<\/code>|<[^>]+>)/gi)
    return parts.map((chunk, idx) => {
        if (idx % 2 === 1) return chunk
        return chunk.replace(MENTION_INLINE_RE, '$1<span class="cm-mention">$2</span>')
    }).join('')
}
