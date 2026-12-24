import { setupSubmit } from './submit'
import { setupTracker } from './tracker'
import { watchSubmissionList } from './submission-list'

function setupWorkspace(signal: AbortSignal) {
    const workspace = document.querySelector<HTMLElement>('[data-problem-workspace]')
    const tabs = document.querySelector<HTMLElement>('[data-practice-tabs]')
    const statement = document.getElementById('statement')
    const solve = document.getElementById('solve')
    if (!workspace || !tabs || !statement || !solve) return
    const tabButtons = Array.from(tabs.querySelectorAll<HTMLButtonElement>('[role=tab]'))
    const mobile = matchMedia('(max-width: 767px)')
    const scroll = { statement: 0, solve: 0 }
    let pane: keyof typeof scroll = location.hash === '#solve' ||
        !!solve.querySelector('[data-submit-errors]:not([hidden])') ? 'solve' : 'statement'

    function render() {
        if (!workspace || !statement || !solve) return
        workspace.dataset.pane = pane
        workspace.classList.toggle('solve-open', workspace.classList.contains('solve-open') || pane === 'solve')
        for (const button of tabButtons) {
            const active = button.getAttribute('aria-controls') === pane
            button.tabIndex = active ? 0 : -1
            button.setAttribute('aria-selected', String(active))
        }
        for (const panel of [statement, solve]) {
            if (mobile.matches) {
                panel.setAttribute('role', 'tabpanel')
                panel.setAttribute('aria-labelledby', panel.id + '-tab')
                panel.tabIndex = 0
            } else {
                panel.removeAttribute('role')
                panel.removeAttribute('tabindex')
                if (panel === solve) panel.setAttribute('aria-labelledby', 'solve-title')
                else panel.removeAttribute('aria-labelledby')
            }
        }
    }

    function show(next: keyof typeof scroll, focus = false) {
        if (next !== pane) {
            scroll[pane] = window.scrollY
            pane = next
        }
        render()
        if (mobile.matches) {
            if (focus) document.getElementById(next + '-tab')?.focus({ preventScroll: true })
            window.scrollTo(0, scroll[next])
        }
    }

    tabs.hidden = false
    for (const button of tabButtons) {
        const key = button.id === 'solve-tab' ? 'solve' : 'statement'
        button.addEventListener('click', () => show(key, true), { signal })
        button.addEventListener('keydown', event => {
            if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
                event.preventDefault()
                show(key === 'solve' ? 'statement' : 'solve', true)
            }
            if (event.key === 'Home' || event.key === 'End') {
                event.preventDefault()
                show(event.key === 'Home' ? 'statement' : 'solve', true)
            }
        }, { signal })
    }
    const jumps = document.querySelectorAll<HTMLAnchorElement>('[data-open-solution], [data-open-statement]')
    for (const link of jumps) {
        link.addEventListener('click', () => {
            show(link.hasAttribute('data-open-statement') ? 'statement' : 'solve')
        }, { signal })
    }
    window.addEventListener('hashchange', () => {
        if (location.hash === '#solve') show('solve')
        if (location.hash === '#statement') show('statement')
    }, { signal })
    mobile.addEventListener('change', render, { signal })
    render()
}

function setupDraftTheme(form: HTMLFormElement, signal: AbortSignal) {
    const themeForm = document.querySelector<HTMLFormElement>('.theme-form')
    const select = themeForm?.querySelector<HTMLSelectElement>('[name=theme]')
    const button = themeForm?.querySelector<HTMLButtonElement>('button')
    if (!themeForm || !select || !button) return

    themeForm.addEventListener('submit', async event => {
        event.preventDefault()
        if (button.disabled) return
        const theme = select.value
        const payload = new FormData(themeForm)
        const oldTheme = document.documentElement.dataset.theme || 'auto'
        button.disabled = true
        try {
            const response = await fetch(themeForm.action, {
                method: 'POST', body: payload, credentials: 'same-origin', signal,
            })
            const page = new DOMParser().parseFromString(await response.text(), 'text/html')
            if (!response.ok || !response.redirected || page.documentElement.dataset.theme !== theme) {
                throw new Error('theme preference not saved')
            }
            document.documentElement.dataset.theme = theme
            document.documentElement.classList.toggle('dark', theme === 'dark' ||
                (theme === 'auto' && matchMedia('(prefers-color-scheme: dark)').matches))
        } catch {
            if (!signal.aborted) {
                select.value = oldTheme
                const notification = form.querySelector<HTMLElement>('[data-theme-notice]')
                if (notification) {
                    notification.textContent = form.dataset.themeFailed || ''
                    notification.hidden = false
                }
            }
        } finally { button.disabled = false }
    }, { signal })
}

export function setupPractice() {
    const lifetime = new AbortController()
    const form = document.querySelector<HTMLFormElement>('[data-ink-submit]')
    const tracker = document.querySelector<HTMLElement>('[data-submission-tracker]')
    const list = document.querySelector<HTMLElement>('[data-visible-submissions]')
    setupWorkspace(lifetime.signal)
    if (form) setupDraftTheme(form, lifetime.signal)
    const dispose = [
        form ? setupSubmit(form) : undefined,
        tracker ? setupTracker(tracker) : undefined,
        list ? watchSubmissionList(list) : undefined,
    ]
    const math = Array.from(document.querySelectorAll<HTMLElement>('[data-ink-math]'))
        .filter(region => /\$\$|\\[[(]|~[^~\n]+~/.test(region.textContent || ''))
    if (math.length) {
        void import('./math').then(module => math.forEach(module.renderMath))
            .catch(() => { /* Keep the rendered statement. */ })
    }
    return () => {
        lifetime.abort()
        dispose.forEach(cleanup => cleanup?.())
    }
}
