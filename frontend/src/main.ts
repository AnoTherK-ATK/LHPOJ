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
if (filterDropdowns.length) {
    document.addEventListener('click', event => {
        for (const dropdown of filterDropdowns) {
            if (event.target instanceof Node && !dropdown.contains(event.target)) dropdown.open = false
        }
    })
}

document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && event.target instanceof HTMLElement) {
        const disclosure = event.target.closest<HTMLDetailsElement>(
            '.site-menu[open], .problem-submission-links[open], .filter-dropdown[open], .submission-rejudge[open]',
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
