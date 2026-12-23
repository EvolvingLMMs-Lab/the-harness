// The server marks the source. Neither message prose nor a URI grants a preview.
export function hasSharedArtifact(row) {
    return row?.has_shared_artifact === true
}

export function previewQuery(kind, row) {
    if (!hasSharedArtifact(row)) return null
    const id = kind === 'moment' ? row.id : kind === 'message' ? row.message_id ?? row.id : null
    if (typeof id !== 'string' || /^(?:seq|pending):/.test(id)
        || !/^[\p{L}\p{N}_-][\p{L}\p{N}_.:-]{0,255}$/u.test(id)) return null
    return { viewer:'owner', [kind + '_id']:id }
}

// Titles may themselves be file paths. Never use the local URI as a display fallback.
export function sourceLabel(ref) {
    const title = typeof ref?.title === 'string' ? ref.title.trim() : ''
    if (title && !/(?:\bfile:|\b[a-z]:[\\/]|\\|^(?:~|\.{0,2})\/)/i.test(title)) return title
    const uri = typeof ref === 'string' ? ref : ref?.uri
    return typeof uri === 'string' && /^https?:\/\//i.test(uri) ? uri : ''
}
