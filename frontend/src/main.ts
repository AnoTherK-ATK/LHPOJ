import '@fontsource-variable/ibm-plex-sans/wght.css'
import '@fontsource-variable/ibm-plex-sans/wght-italic.css'
import '@fontsource/jetbrains-mono/500.css'
import './styles.css'
import './features/problem-list'
import htmx from 'htmx.org'

const systemTheme = matchMedia('(prefers-color-scheme: dark)')
function applyTheme(theme: string) {
    const root = document.documentElement
    root.dataset.theme = theme
    root.classList.toggle('dark', theme === 'dark' || (theme !== 'light' && systemTheme.matches))
}
systemTheme.addEventListener('change', ({ matches }) => {
    const root = document.documentElement
    if (root.dataset.theme === 'auto') root.classList.toggle('dark', matches)
})

const themeForm = document.querySelector<HTMLFormElement>('[data-theme-form]')
for (const form of document.querySelectorAll<HTMLFormElement>('[data-theme-form], [data-language-form]')) {
    form.addEventListener('submit', () => {
        const next = form.querySelector<HTMLInputElement>('input[name="next"]')
        if (next) next.value = location.pathname + location.search + location.hash
    })
}
if (themeForm) {
    const choices = themeForm.querySelectorAll<HTMLButtonElement>('button[name="theme"]')
    const status = themeForm.querySelector<HTMLElement>('[data-theme-status]')
    let saving = false
    themeForm.addEventListener('submit', async event => {
        if (!(event.submitter instanceof HTMLButtonElement)) return
        event.preventDefault()
        if (saving) return
        const nextTheme = event.submitter.value
        const previousTheme = document.documentElement.dataset.theme ?? 'auto'
        const body = new FormData(themeForm)
        body.set('theme', nextTheme)
        saving = true
        if (status) status.hidden = true
        applyTheme(nextTheme)
        choices.forEach(button => button.setAttribute('aria-pressed', String(button.value === nextTheme)))
        try {
            const response = await fetch(themeForm.action, { method: 'POST', credentials: 'same-origin', body })
            if (!response.ok) throw new Error()
            try { localStorage.setItem('lhpoj-theme', nextTheme) } catch { /* The server already saved the theme. */ }
        } catch {
            applyTheme(previousTheme)
            choices.forEach(button => button.setAttribute('aria-pressed', String(button.value === previousTheme)))
            if (status) status.hidden = false
        } finally {
            saving = false
        }
    })
}

// Mobile navigation drawer (GLB-02)
const navToggle = document.querySelector<HTMLButtonElement>('[data-nav-toggle]')
const primaryNav = document.querySelector<HTMLElement>('[data-primary-nav]')
const navBackdrop = document.querySelector<HTMLElement>('[data-nav-backdrop]')
const navClose = document.querySelector<HTMLButtonElement>('[data-nav-close]')
function setDrawerOpen(open: boolean) {
    if (!navToggle || !primaryNav) return
    primaryNav.classList.toggle('is-open', open)
    navToggle.setAttribute('aria-expanded', open ? 'true' : 'false')
    if (navBackdrop) navBackdrop.hidden = !open
    document.body.classList.toggle('nav-drawer-open', open)
}
navToggle?.addEventListener('click', () => setDrawerOpen(!primaryNav?.classList.contains('is-open')))
navClose?.addEventListener('click', () => setDrawerOpen(false))
navBackdrop?.addEventListener('click', () => setDrawerOpen(false))

// Shared ui-dropdown primitive (GLB-03, PROB-01, PROF-05):
// click-outside closes all, opening one closes every other open dropdown, Escape closes active.
const DROPDOWN_SELECTOR = 'details.ui-dropdown, details.site-menu, details.nav-more-menu, details.problem-submission-links, details.problem-manage-links, details[data-filter-dropdown], details.submission-rejudge, .standings-moderation details'
function closeAllDropdowns(except?: Element | null) {
    for (const disclosure of document.querySelectorAll<HTMLDetailsElement>(DROPDOWN_SELECTOR)) {
        if (disclosure.open && disclosure !== except) disclosure.open = false
    }
}
document.addEventListener('click', event => {
    const target = event.target
    if (!(target instanceof Node)) return
    for (const disclosure of document.querySelectorAll<HTMLDetailsElement>(DROPDOWN_SELECTOR)) {
        if (disclosure.open && !disclosure.contains(target)) {
            disclosure.open = false
        }
    }
})
document.addEventListener('toggle', event => {
    const target = event.target
    if (target instanceof HTMLDetailsElement && target.open && target.matches(DROPDOWN_SELECTOR)) {
        closeAllDropdowns(target)
    }
}, true)

// Lightweight same-origin link prefetch on hover/focus (GLB-02)
const prefetchedUrls = new Set<string>()
const PREFETCH_ROUTES = new Set(['/problems/', '/submissions/', '/users/', '/contests/'])
let prefetchTimer = 0
function canPrefetch() {
    const conn = (navigator as Navigator & { connection?: { saveData?: boolean; effectiveType?: string } }).connection
    if (conn?.saveData) return false
    if (conn?.effectiveType && /2g/.test(conn.effectiveType)) return false
    return true
}
function queuePrefetch(event: Event) {
    if (!canPrefetch() || !(event.target instanceof Element)) return
    const anchor = event.target.closest<HTMLAnchorElement>('.primary-nav a[href]')
    if (!anchor || anchor.hasAttribute('download') || anchor.hasAttribute('data-no-prefetch')) return
    if (anchor.target && anchor.target !== '_self') return
    if (anchor.getAttribute('href')?.startsWith('#')) return
    let url: URL
    try { url = new URL(anchor.href, location.href) } catch { return }
    if (url.origin !== location.origin) return
    if (url.pathname === location.pathname && url.search === location.search) return
    if (!PREFETCH_ROUTES.has(url.pathname) || url.search || url.hash) return
    const key = url.pathname
    if (prefetchedUrls.has(key)) return
    window.clearTimeout(prefetchTimer)
    prefetchTimer = window.setTimeout(() => {
        if (prefetchedUrls.has(key)) return
        prefetchedUrls.add(key)
        const link = document.createElement('link')
        link.rel = 'prefetch'
        link.as = 'document'
        link.href = key
        document.head.appendChild(link)
    }, 80)
}
document.addEventListener('pointerenter', queuePrefetch, true)
document.addEventListener('pointerleave', () => window.clearTimeout(prefetchTimer), true)
document.addEventListener('focusin', queuePrefetch)

htmx.config.selfRequestsOnly = true

document.addEventListener('ink:markdown-preview', event => {
    const preview = event.target
    if (!(preview instanceof HTMLElement) || !preview.closest('[data-ink-math-preview]')) return
    preview.classList.add('prose-ink')
    delete preview.dataset.mathReady
    void import('./features/math').then(({ renderMath }) => renderMath(preview)).catch(() => {})
})

if (navigator.clipboard) {
    for (const button of document.querySelectorAll<HTMLButtonElement>('[data-ink-copy]')) {
        const source = document.getElementById(button.dataset.inkCopy ?? '')
        if (!source) continue
        const label = button.textContent
        let restoreLabel = 0
        button.hidden = false
        button.addEventListener('click', async () => {
            window.clearTimeout(restoreLabel)
            try {
                await navigator.clipboard.writeText(source.textContent ?? '')
                button.textContent = button.dataset.copyDone ?? label
            } catch {
                button.textContent = button.dataset.copyFailed ?? label
            }
            restoreLabel = window.setTimeout(() => { button.textContent = label }, 1800)
        })
    }
}

const copySource = document.querySelector<HTMLButtonElement>('[data-copy-source]')
const sourceCode = document.querySelector('[data-source-code] pre')
const copyStatus = document.querySelector('[data-copy-source-status]')
if (copySource && sourceCode && copyStatus && navigator.clipboard) {
    copySource.hidden = false
    copySource.addEventListener('click', async () => {
        try {
            await navigator.clipboard.writeText(sourceCode.textContent ?? '')
            copyStatus.textContent = copySource.dataset.copied ?? ''
        } catch {
            copyStatus.textContent = copySource.dataset.copyFailed ?? ''
        }
    })
}

function enableImageFallbacks(root: ParentNode) {
    for (const image of root.querySelectorAll<HTMLImageElement>('[data-ink-image]')) {
        if (image.dataset.inkImageReady) continue
        image.dataset.inkImageReady = 'true'
        const useFallback = () => {
            const alternate = image.dataset.inkImageAlternate
            if (alternate) {
                delete image.dataset.inkImageAlternate
                image.src = alternate
                return
            }
            image.hidden = true
            const initial = image.nextElementSibling
            if (image.hasAttribute('data-ink-image-initial') && initial instanceof HTMLElement) initial.hidden = false
        }
        image.addEventListener('error', useFallback)
        if (image.complete && !image.naturalWidth) useFallback()
    }
}
enableImageFallbacks(document)
htmx.onLoad(node => {
    if (node instanceof Element) enableImageFallbacks(node)
})

const filterDropdowns = document.querySelectorAll<HTMLDetailsElement>('[data-filter-dropdown]')
for (const dropdown of filterDropdowns) {
    const count = dropdown.querySelector<HTMLElement>('[data-filter-count]')
    if (!count) continue
    dropdown.addEventListener('change', () => {
        const selected = dropdown.querySelectorAll('input:checked').length
        count.textContent = String(selected)
        count.hidden = selected === 0
    })
}

for (const range of document.querySelectorAll<HTMLElement>('[data-management-range]')) {
    const toggle = range.querySelector<HTMLInputElement>('input[name=use_range]')
    const fields = range.querySelectorAll<HTMLInputElement>('input[type=number]')
    if (!toggle) continue
    const update = () => {
        for (const field of fields) {
            field.disabled = !toggle.checked
            field.required = toggle.checked
        }
    }
    update()
    toggle.addEventListener('change', update)
}

document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && event.target instanceof HTMLElement) {
        if (primaryNav?.classList.contains('is-open')) {
            setDrawerOpen(false)
            navToggle?.focus()
            event.preventDefault()
            return
        }
        const disclosure = event.target.closest<HTMLDetailsElement>(
            DROPDOWN_SELECTOR.split(',').map(sel => sel.trim() + '[open]').join(', '),
        )
        if (disclosure) {
            disclosure.open = false
            disclosure.querySelector('summary')?.focus()
            event.preventDefault()
            return
        }
    }
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        const search = document.querySelector<HTMLInputElement>('main .search-control input')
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
