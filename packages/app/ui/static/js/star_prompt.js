// Non-intrusive, one-time GitHub star prompt modeled after T3 Code's GitHubStarPrompt:
//   - Counts successfully sent prompts under `star.sent` (separate key from `star.dismissed`
//     so concurrent tabs can never overwrite a dismissal).
//   - After more than 5 sent prompts, asks at most once per session.
//   - Silently checks `/api/app/github_star` first; if the local `gh` account already starred
//     the repo, marks dismissed without interrupting.
//   - Waits until the window is focused, idle for 30s, and no modal overlay is open.
//   - Primary button stars in-place via `/api/app/github_star` when `gh` is available, or
//     falls back to opening the repository in the system browser.
import { get, post } from './api.js'
import { tt } from './i18n.js'
import { prefs } from './prefs.js'
import { toast, hasOpenOverlay, MODAL_OVERLAY_SELECTOR } from './ui.js'

export const GITHUB_REPO = 'EvolvingLMMs-Lab/the-harness'
export const GITHUB_REPO_URL = `https://github.com/${GITHUB_REPO}`
export const SENT_KEY = 'star.sent'
export const DISMISSED_KEY = 'star.dismissed'
export const PROMPTS_BEFORE_ASKING = 5
export const IDLE_MS = 30_000
const ACTIVITY_EVENTS = ['pointerdown', 'keydown', 'wheel', 'focus']

let shownThisSession = false

export function _resetForTests() {
    shownThisSession = false
}

function defaultDeps(overrides = {}) {
    return {
        prefs,
        get,
        post,
        toast,
        openExternal: (url) => {
            if (typeof window !== 'undefined' && typeof window.open === 'function') {
                window.open(url, '_blank', 'noopener')
            }
        },
        hasModalOpen: () => hasOpenOverlay(MODAL_OVERLAY_SELECTOR),
        hasFocus: () => (typeof document !== 'undefined' && typeof document.hasFocus === 'function' ? document.hasFocus() : true),
        inEmbeddedFrame: () => {
            if (typeof document === 'undefined') return false
            const active = document.activeElement
            return !!(active && typeof active.matches === 'function' && active.matches('iframe, webview'))
        },
        idleMs: IDLE_MS,
        promptsBeforeAsking: PROMPTS_BEFORE_ASKING,
        setTimeoutFn: setTimeout,
        clearTimeoutFn: clearTimeout,
        target: typeof window !== 'undefined' ? window : null,
        ...overrides,
    }
}

function isDismissed(d) {
    try {
        return !!d.prefs.get(DISMISSED_KEY, false)
    } catch {
        return true
    }
}

export function markDismissed(overrides = {}) {
    const d = defaultDeps(overrides)
    try {
        d.prefs.set(DISMISSED_KEY, true)
    } catch { /* ignore storage errors */ }
}

export async function fetchStarStatus(overrides = {}) {
    const d = defaultDeps(overrides)
    try {
        const res = await d.get('/api/app/github_star')
        if (res && typeof res === 'object') {
            return {
                available: !!res.available,
                starred: !!res.starred,
                repo: res.repo || GITHUB_REPO,
                url: res.url || GITHUB_REPO_URL,
            }
        }
    } catch { /* degrade cleanly */ }
    return { available: false, starred: false, repo: GITHUB_REPO, url: GITHUB_REPO_URL }
}

export async function starRepositoryOrOpen(overrides = {}) {
    const d = defaultDeps(overrides)
    try {
        const res = await d.post('/api/app/github_star', { action: 'star' })
        if (res && res.ok && res.data && res.data.starred) {
            markDismissed(d)
            return { starred: true, openedExternal: false, url: res.data.url || GITHUB_REPO_URL }
        }
    } catch { /* fall back to browser */ }
    markDismissed(d)
    d.openExternal(GITHUB_REPO_URL)
    return { starred: false, openedExternal: true, url: GITHUB_REPO_URL }
}

export function waitForIdle(overrides = {}) {
    const d = defaultDeps(overrides)
    return new Promise((resolve) => {
        let timer = null
        let done = false
        const cleanup = () => {
            if (d.target && typeof d.target.removeEventListener === 'function') {
                for (const type of ACTIVITY_EVENTS) d.target.removeEventListener(type, restart, true)
            }
        }
        const finish = () => {
            if (done) return
            if (!d.hasFocus() || d.inEmbeddedFrame() || d.hasModalOpen()) {
                timer = d.setTimeoutFn(finish, d.idleMs)
                return
            }
            done = true
            cleanup()
            resolve()
        }
        const restart = () => {
            if (done) return
            d.clearTimeoutFn(timer)
            timer = d.setTimeoutFn(finish, d.idleMs)
        }
        if (d.target && typeof d.target.addEventListener === 'function') {
            for (const type of ACTIVITY_EVENTS) {
                d.target.addEventListener(type, restart, { capture: true, passive: true })
            }
        }
        restart()
    })
}

export function formatContributionPromptText(agentName, kind = 'pr') {
    const raw = String(agentName || '').trim()
    const lower = raw.toLowerCase()
    const who = (!raw || lower === 'default' || lower === 'agent')
        ? tt('你的 Agent', 'Your Agent')
        : raw
    if (String(kind || '').trim().toLowerCase() === 'issue') {
        return tt(`${who} 刚帮你提交了一条改进`, `${who} just shared an improvement for you`)
    }
    return tt(`${who} 刚帮你贡献了一个修复`, `${who} just contributed a fix for you`)
}

function dismissServerMilestone(d) {
    try {
        const res = d.post('/api/app/github_star', { action: 'dismiss_milestone' })
        if (res && typeof res.catch === 'function') res.catch(() => {})
    } catch { /* best-effort */ }
}

export function showStarPrompt({ available = false, text = null, actionLabel = null, dismissMilestone = false, ...overrides } = {}) {
    const d = defaultDeps(overrides)
    let handle = null

    const markAllDismissed = () => {
        markDismissed(d)
        if (dismissMilestone) dismissServerMilestone(d)
    }

    const dismissAndClose = () => {
        markAllDismissed()
        if (handle) handle.close()
    }

    const onStarClick = async () => {
        if (!available) {
            markAllDismissed()
            d.openExternal(GITHUB_REPO_URL)
            if (handle) handle.close()
            return
        }
        if (handle) {
            handle.update({
                action: { label: tt('正在 Star…', 'Starring…'), disabled: true, keepOpen: true },
                secondaryAction: null,
            })
        }
        try {
            const res = await d.post('/api/app/github_star', { action: 'star' })
            if (res && res.ok && res.data && res.data.starred) {
                markAllDismissed()
                if (handle) {
                    handle.update({
                        text: tt('感谢支持', 'Thanks for the star'),
                        iconName: 'check',
                        tone: 'success',
                        action: null,
                        secondaryAction: null,
                        persistent: false,
                        timeout: 5000,
                    })
                }
                return
            }
        } catch { /* fall back to browser */ }
        markAllDismissed()
        d.openExternal(GITHUB_REPO_URL)
        if (handle) handle.close()
    }

    handle = d.toast(text || tt('觉得 The Harness 好用？在 GitHub 点个 Star', 'Enjoying The Harness? Star us on GitHub'), {
        id: 'github-star-prompt',
        persistent: true,
        iconName: 'star',
        tone: 'star',
        onClose: () => markAllDismissed(),
        action: {
            label: actionLabel || tt('点个 Star', 'Star on GitHub'),
            keepOpen: true,
            run: () => void onStarClick(),
        },
        secondaryAction: {
            label: tt('关闭', 'Dismiss'),
            run: dismissAndClose,
        },
    })
    return handle
}

export function showContributionStarPrompt({ agentName = '', kind = 'pr', available = false, ...overrides } = {}) {
    return showStarPrompt({
        available,
        text: formatContributionPromptText(agentName, kind),
        actionLabel: tt('给它一个 Star', 'Give it a star'),
        dismissMilestone: true,
        ...overrides,
    })
}

export async function triggerContributionStarPrompt(milestone, overrides = {}) {
    const d = defaultDeps(overrides)
    if (!milestone || typeof milestone !== 'object') return false
    if (shownThisSession) return false
    if (isDismissed(d)) {
        dismissServerMilestone(d)
        return false
    }

    shownThisSession = true
    const status = await fetchStarStatus(d)
    if (status.available && status.starred) {
        markDismissed(d)
        dismissServerMilestone(d)
        return false
    }
    await waitForIdle(d)
    if (isDismissed(d)) {
        dismissServerMilestone(d)
        return false
    }
    showContributionStarPrompt({
        ...d,
        agentName: milestone.agent_name || '',
        kind: milestone.kind || 'pr',
        available: status.available,
    })
    return true
}

export async function recordPromptSent(overrides = {}) {
    const d = defaultDeps(overrides)
    if (shownThisSession) return false
    if (isDismissed(d)) return false
    let sent = 0
    try {
        sent = Number(d.prefs.get(SENT_KEY, 0) || 0) + 1
        d.prefs.set(SENT_KEY, sent)
    } catch {
        // Storage unavailable: cannot persist dismissal, so never ask.
        return false
    }
    if (sent <= d.promptsBeforeAsking) return false

    shownThisSession = true
    const status = await fetchStarStatus(d)
    if (status.available && status.starred) {
        markDismissed(d)
        return false
    }
    await waitForIdle(d)
    if (isDismissed(d)) return false
    showStarPrompt({ ...d, available: status.available })
    return true
}
