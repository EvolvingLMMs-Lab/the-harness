// Sharing is bound to a server record. A URI may hint at a card, never authorize a read.
const local = uri => typeof uri === 'string' && /^file:\/\//i.test(uri)
export function hasSharedArtifact(row) {
    const ref = row?.source_ref
    return ref?.kind === 'artifact' || local(ref?.uri)
        || (Array.isArray(row?.target_ids) && row.target_ids.some(local))
        || (Array.isArray(row?.media) && row.media.some(item => local(item?.uri)))
}

export function previewQuery(kind, row) {
    const id = kind === 'moment' ? row?.id : kind === 'message' ? row?.message_id : null
    if (typeof id !== 'string' || !/^[\p{L}\p{N}_-][\p{L}\p{N}_.:-]{0,255}$/u.test(id)) return null
    return { viewer:'owner', [kind + '_id']:id }
}
