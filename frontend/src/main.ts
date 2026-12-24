import '@fontsource/fraunces/latin-700.css'
import '@fontsource/fraunces/vietnamese-700.css'
import '@fontsource/noto-sans/latin-400.css'
import '@fontsource/noto-sans/vietnamese-400.css'
import '@fontsource/noto-sans/latin-600.css'
import '@fontsource/noto-sans/vietnamese-600.css'
import '@fontsource/jetbrains-mono/latin-500.css'
import './styles.css'
import './features/problem-list'
import htmx from 'htmx.org'

const systemTheme = matchMedia('(prefers-color-scheme: dark)')
systemTheme.addEventListener('change', ({ matches }) => {
    const root = document.documentElement
    if (root.dataset.theme === 'auto') root.classList.toggle('dark', matches)
})

htmx.config.selfRequestsOnly = true

for (const emblem of document.querySelectorAll<HTMLImageElement>('[data-award-image]')) {
    const useFallback = () => {
        const alternate = emblem.dataset.awardAlternate
        if (alternate) {
            delete emblem.dataset.awardAlternate
            emblem.src = alternate
            return
        }
        emblem.hidden = true
        const initial = emblem.nextElementSibling
        if (initial instanceof HTMLElement) initial.hidden = false
    }
    emblem.addEventListener('error', useFallback)
    if (emblem.complete && !emblem.naturalWidth) useFallback()
}

document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && event.target instanceof HTMLElement) {
        const disclosure = event.target.closest<HTMLDetailsElement>('.site-menu[open], .problem-submission-links[open]')
        if (disclosure) {
            disclosure.open = false
            disclosure.querySelector('summary')?.focus()
            event.preventDefault()
            return
        }
    }
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        const search = document.querySelector<HTMLInputElement>('#problem-search')
        if (search) {
            event.preventDefault()
            search.select()
            search.focus()
        }
    }
    const menu = document.querySelector<HTMLDetailsElement>('.site-menu[open]')
    if (event.key === 'Escape' && menu && menu.contains(document.activeElement)) {
        menu.open = false
        menu.querySelector('summary')?.focus()
    }
})

const practiceSelector = '[data-problem-workspace], [data-ink-submit], [data-submission-tracker], ' +
    '[data-visible-submissions], [data-ink-math]'
let disposeCommunity: (() => void) | undefined
let communityLoading = false

async function startCommunity() {
    if (!document.querySelector('#comments, [data-community-preview], [data-rating-chart], [data-ink-tool-form]') ||
        disposeCommunity || communityLoading) return
    communityLoading = true
    try {
        const module = await import('./features/community')
        if (pageActive) disposeCommunity = module.setupCommunity()
    } catch { /* Forms and links are available without scripts. */ }
    finally { communityLoading = false }
}

let disposeStandings: (() => void) | undefined
let standingsLoading = false
let countdownTimer = 0

async function startContest() {
    const countdowns = Array.from(document.querySelectorAll<HTMLElement>('[data-contest-deadline]'))
    if (countdowns.length && !countdownTimer) {
        const update = () => {
            for (const timer of countdowns) {
                const remaining = Math.max(0, Math.ceil((Date.parse(timer.dataset.contestDeadline || '') - Date.now()) / 1000))
                if (!Number.isFinite(remaining)) continue
                timer.textContent = [Math.floor(remaining / 3600), Math.floor(remaining / 60) % 60, remaining % 60]
                    .map(unit => String(unit).padStart(2, '0')).join(':')
            }
        }
        update()
        countdownTimer = window.setInterval(update, 1000)
    }
    const root = document.querySelector<HTMLElement>('[data-contest-standings]')
    if (!root || standingsLoading || disposeStandings) return
    standingsLoading = true
    try {
        const module = await import('./features/contest')
        if (pageActive) disposeStandings = module.mountStandings(root)
    } catch { /* Keep the server-rendered standings. */ }
    finally { standingsLoading = false }
}
let disposePractice: (() => void) | undefined
let pageActive = true
let practiceLoading = false

async function startPractice() {
    if (!document.querySelector(practiceSelector) || disposePractice || practiceLoading) return
    practiceLoading = true
    try {
        const module = await import('./features/practice')
        if (pageActive) disposePractice = module.setupPractice()
    } catch { /* The server-rendered forms and links still work. */ }
    finally { practiceLoading = false }
}

void startPractice()
void startContest()
void startCommunity()

const sourceDiff = document.querySelector<HTMLElement>('[data-source-diff]')
if (sourceDiff) void import('./features/source-diff').then(module => module.showSourceDiff(sourceDiff)).catch(() => {})
window.addEventListener('pagehide', () => {
    clearInterval(countdownTimer)
    countdownTimer = 0
    disposeStandings?.()
    disposeStandings = undefined
    pageActive = false
    disposePractice?.()
    disposePractice = undefined
    disposeCommunity?.()
    disposeCommunity = undefined
})
window.addEventListener('pageshow', () => {
    pageActive = true
    void startPractice()
    void startContest()
    void startCommunity()
})
