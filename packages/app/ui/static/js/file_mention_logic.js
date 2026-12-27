// Pure helpers for directory-aware @file: mention navigation in the desktop composer.

export function parseFileMentionQuery(q) {
    let normalized = String(q || '').replace(/\\/g, '/')
    while (normalized.startsWith('./')) normalized = normalized.slice(2)
    const slash = normalized.lastIndexOf('/')
    if (slash < 0) {
        return { normalized, dirPrefix: '', nameFilter: normalized, parentDir: '' }
    }
    const dirPrefix = normalized.slice(0, slash).replace(/^\/+|\/+$/g, '')
    const nameFilter = normalized.slice(slash + 1)
    const parentSlash = dirPrefix.lastIndexOf('/')
    const parentDir = parentSlash >= 0 ? dirPrefix.slice(0, parentSlash) : ''
    return { normalized, dirPrefix, nameFilter, parentDir }
}

export function buildFileMentionItem(match, { dirPrefix = '', folder = '', tt }) {
    const rawPath = String((match && match.path) || '').replace(/\\/g, '/').replace(/^\/+|\/+$/g, '')
    const isDir = Boolean(match && match.dir)
    const prefix = dirPrefix ? `${dirPrefix}/` : ''
    const displayPath = prefix && rawPath.startsWith(prefix) ? rawPath.slice(prefix.length) : rawPath
    if (isDir) {
        return {
            icon: 'folder',
            label: `${displayPath}/`,
            sub: tt('文件夹', 'Folder'),
            drill: `@file:${rawPath}/`,
            mono: true,
        }
    }
    return {
        icon: 'file',
        label: displayPath,
        sub: dirPrefix || folder || '',
        insert: `@file:${rawPath} `,
        mono: true,
    }
}

export function buildScopedFileMentionMenu({ q = '', folder = null, matches = [], inDir = undefined, tt, maxItems = 40 }) {
    const { dirPrefix, nameFilter, parentDir } = parseFileMentionQuery(q)
    const isValidDir = Boolean(dirPrefix) && inDir === true
    const items = dirPrefix
        ? [{
            back: true,
            icon: 'arrowLeft',
            label: tt('返回上一级', 'Up'),
            sub: dirPrefix,
            drill: parentDir ? `@file:${parentDir}/` : '@file:',
        }]
        : []
    const hasFolder = Boolean(folder)
    const showCurrentDir = hasFolder && isValidDir && !nameFilter
    if (showCurrentDir) {
        items.push({
            icon: 'folder',
            label: `${dirPrefix}/`,
            sub: tt('引用此文件夹', 'Select folder'),
            insert: `@file:${dirPrefix} `,
            mono: true,
            currentDir: true,
        })
    }

    const rows = (Array.isArray(matches) ? matches : [])
        .slice(0, maxItems)
        .map((m) => buildFileMentionItem(m, { dirPrefix: isValidDir ? dirPrefix : '', folder: folder || '', tt }))

    if (rows.length) {
        items.push(...rows)
    } else if (!hasFolder) {
        items.push({
            icon: 'folder',
            label: tt('文件夹不可用', 'Folder unavailable'),
            hint: true,
        })
    } else if (isValidDir && !nameFilter) {
        items.push({
            icon: 'folder',
            label: tt('空文件夹', 'Empty folder'),
            sub: dirPrefix,
            hint: true,
        })
    } else {
        items.push({
            icon: 'folder',
            label: tt('没有匹配的文件', 'No matching files'),
            sub: q,
            hint: true,
        })
    }

    const firstChildIdx = items.findIndex((it) => it && !it.head && !it.hint && !it.back && !it.currentDir)
    const firstNonBackIdx = items.findIndex((it) => it && !it.head && !it.hint && !it.back)
    const firstAnyIdx = items.findIndex((it) => it && !it.head && !it.hint)
    const index = firstChildIdx >= 0 ? firstChildIdx : (firstNonBackIdx >= 0 ? firstNonBackIdx : firstAnyIdx)
    return { items, index }
}
