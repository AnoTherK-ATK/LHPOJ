import { setupSubmit } from './submit'
import { setupTracker } from './tracker'
import { watchSubmissionList } from './submission-list'
import { setupSamples } from './samples'

function setupWorkspace(signal: AbortSignal) {
    const workspace = document.querySelector<HTMLElement>('[data-problem-workspace]')
    const statementWorkspace = workspace?.querySelector('[data-statement-workspace]')
    const aside = workspace?.querySelector('[data-problem-aside]')
    const tabs = document.querySelector<HTMLElement>('[data-practice-tabs]')
    const statement = document.getElementById('statement')
    const solve = document.getElementById('solve')
    if (!workspace || !statementWorkspace || !aside || !tabs || !statement || !solve) return
    const tabButtons = Array.from(tabs.querySelectorAll<HTMLButtonElement>('[role=tab]'))
    const mobile = matchMedia('(max-width: 767px)')
    const scroll = { statement: 0, solve: 0 }
    let pane: keyof typeof scroll = location.hash === '#solve' ||
        !!solve.querySelector('[data-submit-errors]:not([hidden])') ? 'solve' : 'statement'

    function render() {
        if (!workspace || !statementWorkspace || !aside || !statement || !solve) return
        const solveParent = mobile.matches ? statementWorkspace : aside
        if (solve.parentElement !== solveParent) solveParent.append(solve)
        workspace.dataset.pane = pane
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
    const submitLink = aside.querySelector<HTMLElement>('[data-open-solution]')
    for (const link of jumps) {
        link.addEventListener('click', event => {
            if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
            const next = link.hasAttribute('data-open-statement') ? 'statement' : 'solve'
            if (next === 'statement' && !solve.contains(link)) {
                show('statement')
                return
            }
            event.preventDefault()
            if (location.hash !== '#' + next) history.pushState(null, '', '#' + next)
            show(next, mobile.matches && next === 'statement')
            if (next === 'solve') {
                solve.querySelector<HTMLElement>('[data-open-statement]')?.focus()
            } else if (!mobile.matches) {
                submitLink?.focus()
            }
        }, { signal })
    }
    window.addEventListener('hashchange', () => {
        if (location.hash === '#solve') show('solve')
        if (!location.hash || location.hash === '#statement') show('statement')
    }, { signal })
    mobile.addEventListener('change', render, { signal })
    render()
}

function setupSampleCopyButtons(signal: AbortSignal) {
    if (!navigator.clipboard) return
    const containers = document.querySelectorAll<HTMLElement>('[data-copy-label]')
    for (const container of containers) {
        const label = container.dataset.copyLabel || ''
        const done = container.dataset.copyDone || label
        const failed = container.dataset.copyFailed || label
        if (!label) continue
        for (const pre of container.querySelectorAll<HTMLPreElement>('pre')) {
            if (pre.parentElement?.classList.contains('sample-io-block')) continue
            if (pre.closest('.codehilite')) continue
            const wrapper = document.createElement('div')
            wrapper.className = 'sample-io-block'
            const header = document.createElement('div')
            header.className = 'sample-io-header'
            const btn = document.createElement('button')
            btn.type = 'button'
            btn.className = 'sample-copy-btn ui-btn ui-btn--secondary'
            btn.textContent = label
            btn.setAttribute('aria-live', 'polite')
            let timer = 0
            btn.addEventListener('click', async () => {
                window.clearTimeout(timer)
                const source = pre.querySelector('code') ?? pre
                try {
                    await navigator.clipboard.writeText(source.textContent ?? '')
                    btn.textContent = done
                } catch {
                    btn.textContent = failed
                }
                timer = window.setTimeout(() => { btn.textContent = label }, 1800)
            }, { signal })
            header.append(btn)
            const panel = pre.closest('.sample-panel')
            if (panel) {
                panel.querySelector('.sample-copy-btn')?.remove()
                panel.querySelector('.sample-io-header')?.append(btn)
            }
            else {
                pre.before(wrapper)
                wrapper.append(header, pre)
            }
        }
    }
}

export function setupPractice() {
    const lifetime = new AbortController()
    const form = document.querySelector<HTMLFormElement>('[data-ink-submit]')
    const tracker = document.querySelector<HTMLElement>('[data-submission-tracker]')
    const list = document.querySelector<HTMLElement>('[data-visible-submissions]')
    setupWorkspace(lifetime.signal)
    setupSamples(lifetime.signal)
    setupSampleCopyButtons(lifetime.signal)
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
