// The app's icons: line drawings on a 16 px grid in the colour of the text around them, round
// ends like the rail's. An icon never stands alone: the button that carries it has
// a name (aria-label) and a tooltip (ui.js ic()).

const PATHS = {
    bell: 'M4 11V7a4 4 0 0 1 8 0v4l1.5 1.5h-11zM6.5 14.5h3',
    inbox: 'M2.5 3.5h11l1 6v3.5h-13V9.5zM2.5 9.5h3l1.2 1.8h2.6l1.2-1.8h3',
    search: 'M7 12A5 5 0 1 0 7 2a5 5 0 0 0 0 10zM10.8 10.8l3.7 3.7',
    sidebar: 'M2 3h12v10H2zM6 3v10',
    edit: 'M3 13h3l7-7-3-3-7 7zM9 4l3 3',
    calendar: 'M2 4h12v10H2zM2 7h12M5 2v3M11 2v3',
    settings: 'M2 5h7M12 5h2M2 11h2M7 11h7M9 3.5h3v3H9zM4 9.5h3v3H4z',
    timeline: 'M2 4h7M5 8h9M3 12h6',
    context: 'M2 4h12M2 8h12M2 12h8',
    terminal: 'M2 3h12v10H2zM4.5 6.5 7 8 4.5 9.5M8.5 10h3',
    browser: 'M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2zM2 8h12M8 2c-2.2 2-2.2 10 0 12M8 2c2.2 2 2.2 10 0 12',
    files: 'M2 4h4.5L8 5.5h6V13H2z',
    changes: 'M8 2v6M5 5h6M5 12h6',
    send: 'M8 13V3M4 7l4-4 4 4',
    plus: 'M8 3v10M3 8h10',
    minus: 'M3 8h10',
    more: 'M3.2 8h.6M7.7 8h.6M12.2 8h.6',
    pin: 'M6 2h4l-.5 5L12 9H4l2.5-2zM8 9v5',
    archive: 'M2 3h12v3H2zM3 6v7h10V6M6.5 9h3',
    trash: 'M3 4h10M6 4V2.5h4V4M4.5 4 5 13.5h6L11.5 4M6.8 6.5v5M9.2 6.5v5',
    copy: 'M5.5 5.5h8v8h-8zM3 10.5h-.5v-8h8V3',
    close: 'M3.5 3.5l9 9M12.5 3.5l-9 9',
    check: 'M3 8.5l3.2 3.2L13 5',
    undo: 'M5.5 3 2.5 6l3 3M2.5 6H10a3.5 3.5 0 0 1 0 7H6',
    redo: 'M10.5 3l3 3-3 3M13.5 6H6a3.5 3.5 0 0 0 0 7h4',
    retry: 'M13 8a5 5 0 1 1-1.5-3.5M13 2.5v3h-3',
    down: 'M4 6l4 4 4-4',
    up: 'M4 10l4-4 4 4',
    right: 'M6 4l4 4-4 4',
    left: 'M10 4l-4 4 4 4',
    latest: 'M8 3v10M4 9l4 4 4-4',
    menu: 'M2 4h12M2 8h12M2 12h12',
    shield: 'M8 2l5 2v4c0 3-2 5-5 6-3-1-5-3-5-6V4z',
    keyboard: 'M1.5 4h13v8h-13zM4 7h.01M6.7 7h.01M9.3 7h.01M12 7h.01M5 9.5h6',
    user: 'M8 8a2.8 2.8 0 1 0 0-5.6A2.8 2.8 0 0 0 8 8zM2.8 13.8c.5-2.6 2.5-3.8 5.2-3.8s4.7 1.2 5.2 3.8',
    link: 'M6.8 9.2a2.6 2.6 0 0 0 3.7 0l2.2-2.2a2.6 2.6 0 0 0-3.7-3.7l-.9.9M9.2 6.8a2.6 2.6 0 0 0-3.7 0L3.3 9a2.6 2.6 0 0 0 3.7 3.7l.9-.9',
    users: 'M6 7.5a2.3 2.3 0 1 0 0-4.6 2.3 2.3 0 0 0 0 4.6zM1.8 13c.3-2.3 1.9-3.4 4.2-3.4s3.9 1.1 4.2 3.4M10.6 3.2a2.2 2.2 0 0 1 0 4.1M12 9.9c1.3.5 2.1 1.5 2.3 3.1',
    userPlus: 'M6.5 7.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5zM2 13.3c.4-2.4 2.1-3.6 4.5-3.6s4.1 1.2 4.5 3.6M12.5 4.5v4M10.5 6.5h4',
    chart: 'M2.5 13.5h11M4.5 11V8M8 11V3.5M11.5 11V6',
    smile: 'M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2zM5.5 9.5c1.2 1.8 3.8 1.8 5 0M6 6.3v.2M10 6.3v.2',
    attach: 'M13 7.3l-5.1 5.1a3 3 0 0 1-4.3-4.3l5.3-5.2a2 2 0 0 1 2.8 2.8L6.5 11a1 1 0 0 1-1.4-1.4L9.8 5',
    mute: 'M4 11V7a4 4 0 0 1 6.5-3.1M12 7v4l1.5 1.5H6M6.5 14.5h3M2 2l12 12',
    square: 'M3 4h10v8H3z',
    arrow: 'M3 13 13 3M7 3h6v6',
    text: 'M3.5 4.5V3h9v1.5M8 3v10M6.3 13h3.4',
    mosaic: 'M2.5 2.5h11v11h-11zM8 2.5v11M2.5 8h11M5.2 5.2h.01M10.8 10.8h.01',
    select: 'M2.5 3.5h3v3h-3zM2.5 9.5h3v3h-3zM8 5h6M8 11h6',
    reply: 'M6 4L2.5 7.5 6 11M2.5 7.5H10a3.5 3.5 0 0 1 3.5 3.5v1',
    forward: 'M10 4l3.5 3.5L10 11M13.5 7.5H6A3.5 3.5 0 0 0 2.5 11v1',
    clock: 'M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2zM8 5v3l2 2',
    play: 'M5 3l8 5-8 5z',
    log: 'M4 2h6l3 3v9H4zM6 8h5M6 11h5',
    model: 'M8 2l1.6 4.4L14 8l-4.4 1.6L8 14l-1.6-4.4L2 8l4.4-1.6z',
    folder: 'M2 4h4.5L8 5.5h6V13H2z',
    file: 'M4 2h6l3 3v9H4zM10 2v3h3',
    image: 'M2 3h12v10H2zM2 11l3.5-3.5 3 3 2-2L14 12M10.5 6h.01',
    alert: 'M8 2.5l6 11H2zM8 7v3M8 12h.01',
    command: 'M3 6l3 2-3 2M8 11h5',
    sliders: 'M2 4h3M9 4h5M5 2.5v3h4v-3zM2 12h6M12 12h2M8 10.5v3h4v-3z',
    folderPlus: 'M2 4h4.5L8 5.5h6V13H2zM8 7.5v3M6.5 9h3',
    external: 'M9 3h4v4M13 3l-5 5M6 4H3v9h9v-3',
    branch: 'M5 3v10M5 10c0-2 6-2 6-5M5 3a1.2 1.2 0 1 0 0 .01M5 13a1.2 1.2 0 1 0 0 .01M11 5a1.2 1.2 0 1 0 0 .01',
    plan: 'M3 4h10M3 8h7M3 12h5M11 11l1.5 1.5L15 9.5',
    rewind: 'M4.5 6.5h5.5a3.5 3.5 0 1 1 0 7H6.5M4.5 6.5L7 4M4.5 6.5L7 9',
    bolt: 'M9 1.5L3.5 9H8l-1 5.5L12.5 7H8z',
    server: 'M2.5 3h11v4h-11zM2.5 9h11v4h-11zM5 5h.01M5 11h.01',
    arrowLeft: 'M12.5 8H3.5M7 4.5L3.5 8L7 11.5',
    arrowRight: 'M3.5 8h9M9 4.5L12.5 8L9 11.5',
    overview: 'M2 3h12v10H2zM10 3v10',
    filter: 'M2.5 4h11M4.5 8h7M6.5 12h3',
    plugins: 'M6 2v3M10 2v3M4 5h8v3a4 4 0 0 1-8 0zM8 12v2',
    pr: 'M5 3v10M11 13V6a2 2 0 0 0-2-2H7.5M9.5 2L7.5 4l2 2M5 3a1.2 1.2 0 1 0 0 .01M5 13a1.2 1.2 0 1 0 0 .01M11 13a1.2 1.2 0 1 0 0 .01',
    chat: 'M2.5 3h11v8H6.5L3.5 13.5V11h-1z',
    moreVert: 'M8 3.2v.6M8 7.7v.6M8 12.2v.6',
    maximize: 'M3 6V3h3M10 3h3v3M13 10v3h-3M6 13H3v-3',
    minimize: 'M6 3v3H3M10 3v3h3M13 10h-3v3M3 10h3v3',
    cut: 'M6.3 4.5a1.8 1.8 0 1 1-3.6 0a1.8 1.8 0 0 1 3.6 0M6.3 11.5a1.8 1.8 0 1 1-3.6 0a1.8 1.8 0 0 1 3.6 0M6 5.5l7.5 6.5M6 10.5l7.5-6.5',
    paste: 'M5.5 2h5v2.5h-5zM10.5 3.25H13V14H3V3.25h2.5',
    selectAll: 'M2.5 5.5v-3h3M10.5 2.5h3v3M13.5 10.5v3h-3M5.5 13.5h-3v-3M5.5 5.5h5v5h-5z',
    clear: 'M2.5 4h11M2.5 8h7M2.5 12h4.5M9.5 9.5l4 4M13.5 9.5l-4 4',
    download: 'M8 2.5v7.5M4.5 7l3.5 3.5L11.5 7M3 13h10',
    home: 'M2.5 7.5L8 2.5l5.5 5M4 6.5V13.5h8V6.5',
    star: 'M8 2.1l1.8 3.65 4.03.59-2.92 2.84.69 4.02L8 11.3l-3.6 1.9.69-4.02-2.92-2.84 4.03-.59z',
    share: 'M13.1 3.5a1.6 1.6 0 1 0 0 .01M6.1 8a1.6 1.6 0 1 0 0 .01M13.1 12.5a1.6 1.6 0 1 0 0 .01M5.9 7.1l4.2-2.7M5.9 8.9l4.2 2.7',
    merge: 'M5 3v10M5 10c0-2.5 6-2.5 6-5V3M8.5 5.2L11 2.7l2.5 2.5',
}

// stop is the one filled shape: the square of a transport control
const FILLED = { stop: 'M4 4h8v8H4z' }

// Those of the rail, on a grid of 24
const PAGES = {
    'page-messages': '<path d="M5 4.5h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H9.5L5.5 20.5v-3H5a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2z"/><line x1="7.5" y1="9.5" x2="16.5" y2="9.5"/><line x1="7.5" y1="13" x2="13" y2="13"/>',
    'page-work': '<path d="M3 7a2 2 0 0 1 2-2h4.2l2 2.2H19a2 2 0 0 1 2 2V18a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z"/><line x1="3" y1="10.8" x2="21" y2="10.8"/>',
    'page-calendar': '<rect x="3.5" y="5" width="17" height="15.5" rx="2"/><line x1="8" y1="3" x2="8" y2="6.5"/><line x1="16" y1="3" x2="16" y2="6.5"/><line x1="3.5" y1="10" x2="20.5" y2="10"/><rect x="10.5" y="13.5" width="3" height="3" rx="0.6" fill="currentColor" stroke="none"/>',
    'page-customize': '<line x1="3.5" y1="8" x2="6.5" y2="8"/><line x1="11.5" y1="8" x2="20.5" y2="8"/><rect x="6.5" y="5.5" width="5" height="5" rx="1.4"/><line x1="3.5" y1="16" x2="12.5" y2="16"/><line x1="17.5" y1="16" x2="20.5" y2="16"/><rect x="12.5" y="13.5" width="5" height="5" rx="1.4"/>',
    'page-moments': '<rect x="4" y="3" width="16" height="18" rx="2"/><rect x="7" y="6" width="10" height="6.5" rx="1"/><line x1="7" y1="15.5" x2="16.5" y2="15.5"/><line x1="7" y1="18.3" x2="12.5" y2="18.3"/>',
    'page-inbox': '<path d="M5 5h14l2 8.5V18a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18v-4.5L5 5z"/><path d="M3 13.5h5l1.6 2.6h4.8l1.6-2.6h5"/>',
    'page-more': '<line x1="4.5" y1="7" x2="19.5" y2="7"/><line x1="4.5" y1="12" x2="19.5" y2="12"/><line x1="4.5" y1="17" x2="19.5" y2="17"/>',
}

export function icon(name, size = 16) {
    if (PAGES[name]) {
        return `<svg class="i" viewBox="0 0 24 24" width="${size}" height="${size}" aria-hidden="true" focusable="false"`
            + ` fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${PAGES[name]}</svg>`
    }
    const filled = FILLED[name]
    const d = filled || PATHS[name] || ''
    return `<svg class="i" viewBox="0 0 16 16" width="${size}" height="${size}" aria-hidden="true" focusable="false"`
        + (filled ? ` fill="currentColor" stroke="none"` : ` fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"`)
        + `><path d="${d}"/></svg>`
}
