// The content of a message as the host takes it: the content blocks of the Agent Client Protocol, in the order they were said.
// `files` are attachments as the host gave them (their id names them there).
export const contentOf = (text, files = []) => [
    ...(String(text || '').trim() ? [{ type: 'text', text }] : []),
    ...files.map(({ id, name }) => ({ type: 'resource_link', uri: `attachment:${id}`, name: name || id })),
]
