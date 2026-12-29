// The one time that the window asks for a star on GitHub: after more than 5 messages were sent, once the window
// has been left alone for 30 seconds with nothing open over it. Nothing is asked of GitHub before the button is
// pressed. The button stars the repository with the account that `gh` is signed in to on this computer, and
// opens its page in the browser where that cannot be done; the card says both. Settings > About has the same button.
import { post } from './api.js'
import { tt } from './i18n.js'
import { prefs } from './prefs.js'
import { toast, hasOpenOverlay, MODAL_OVERLAY_SELECTOR } from './ui.js'

export const GITHUB_REPO = 'EvolvingLMMs-Lab/the-harness'
export const GITHUB_REPO_URL = `https://github.com/${GITHUB_REPO}`
export const SENT_KEY = 'star.sent'
export const DISMISSED_KEY = 'star.dismissed' // kept apart from the count, so that another window cannot write over it
export const STARRED_KEY = 'star.starred'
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
        post,
        toast,
        openExternal: (url) => window.open(url, '_blank', 'noopener'),
        hasModalOpen: () => hasOpenOverlay(MODAL_OVERLAY_SELECTOR),
        hasFocus: () => document.hasFocus(),
        inEmbeddedFrame: () => !!document.activeElement?.matches?.('iframe, webview'),
        idleMs: IDLE_MS,
        // A browser refuses its timers when they are called as methods of another object.
        setTimeoutFn: (run, ms) => setTimeout(run, ms),
        clearTimeoutFn: (timer) => clearTimeout(timer),
        target: typeof window !== 'undefined' ? window : null,
        ...overrides,
    }
}

// What pressing the button does, said where it is pressed.
export const starDoes = () => tt('用这台电脑上 gh 登录的 GitHub 账号；没有登录就打开网页', 'With the GitHub account that gh is signed in to; without one, the page opens')
export const isStarred = () => !!prefs.get(STARRED_KEY, false)

// Stars the repository, or opens its page. True once it is starred.
export async function star(overrides = {}) {
    const d = defaultDeps(overrides)
    d.prefs.set(DISMISSED_KEY, true)
    const r = await d.post('/api/app/github_star', { action: 'star' })
    if (r.ok && r.data?.starred) {
        d.prefs.set(STARRED_KEY, true)
        return true
    }
    d.openExternal(GITHUB_REPO_URL)
    return false
}

export function waitForIdle(overrides = {}) {
    const d = defaultDeps(overrides)
    return new Promise((resolve) => {
        let timer = null
        const cleanup = () => {
            for (const type of ACTIVITY_EVENTS) d.target?.removeEventListener(type, restart, true)
        }
        const finish = () => {
            if (!d.hasFocus() || d.inEmbeddedFrame() || d.hasModalOpen()) {
                timer = d.setTimeoutFn(finish, d.idleMs)
                return
            }
            cleanup()
            resolve()
        }
        const restart = () => {
            d.clearTimeoutFn(timer)
            timer = d.setTimeoutFn(finish, d.idleMs)
        }
        for (const type of ACTIVITY_EVENTS) d.target?.addEventListener(type, restart, { capture: true, passive: true })
        restart()
    })
}

export function showStarPrompt(overrides = {}) {
    const d = defaultDeps(overrides)
    const handle = d.toast(tt('给 Ghost Bot 点个 Star？', 'Star Ghost Bot on GitHub?'), {
        id: 'github-star-prompt',
        fix: starDoes(),
        persistent: true,
        iconName: 'star',
        tone: 'star',
        onClose: () => d.prefs.set(DISMISSED_KEY, true),
        action: {
            label: tt('点 Star', 'Star'),
            keepOpen: true,
            run: async () => {
                handle.update({ action: { label: tt('正在点 Star…', 'Starring…'), disabled: true, keepOpen: true }, secondaryAction: null })
                if (!await star(d)) return handle.close()
                handle.update({ text: tt('已点 Star', 'Starred'), fix: '', iconName: 'check', tone: 'success', action: null, persistent: false, timeout: 5000 })
            },
        },
        secondaryAction: { label: tt('关闭', 'Dismiss') },
    })
    return handle
}

export async function recordPromptSent(overrides = {}) {
    const d = defaultDeps(overrides)
    if (shownThisSession || d.prefs.get(DISMISSED_KEY, false)) return false
    const sent = Number(d.prefs.get(SENT_KEY, 0) || 0) + 1
    d.prefs.set(SENT_KEY, sent)
    // Where nothing is kept, that it was dismissed would not be either: it is never asked there.
    if (sent <= PROMPTS_BEFORE_ASKING || d.prefs.get(SENT_KEY, 0) !== sent) return false

    shownThisSession = true
    await waitForIdle(d)
    if (d.prefs.get(DISMISSED_KEY, false)) return false
    showStarPrompt(d)
    return true
}
