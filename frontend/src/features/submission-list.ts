export function watchSubmissionList(root: HTMLElement) {
    const message = root.dataset.newResults
    const note = root.querySelector<HTMLElement>('[data-new-results-note]')
    if (!message || !note) return () => {}

    const latest = root.querySelector<HTMLElement>('[data-submitted-at]')?.dataset.submittedAt
    const latestTime = latest ? Date.parse(latest) : 0
    const lifetime = new AbortController()
    let timer = 0

    async function check() {
        try {
            if (document.hidden) return
            const response = await fetch(location.href, {
                signal: lifetime.signal, credentials: 'same-origin', cache: 'no-store',
            })
            if (!response.ok || response.redirected) return
            const page = new DOMParser().parseFromString(await response.text(), 'text/html')
            const table = page.querySelector('#ink-submission-list')
            if (!table) return
            const rows = Array.from(table.querySelectorAll<HTMLElement>('[data-submitted-at]'))
            const newer = rows.filter(row => Date.parse(row.dataset.submittedAt || '') > latestTime)
            if (newer.length) {
                const status = note?.querySelector('[role=status]')
                if (status) status.textContent = message || ''
                if (note) note.hidden = false
            }
        } catch { /* A manual refresh remains available. */ }
        finally {
            if (!lifetime.signal.aborted && note?.hidden) timer = window.setTimeout(() => void check(), 20000)
        }
    }

    timer = window.setTimeout(() => void check(), 15000)
    return () => {
        clearTimeout(timer)
        lifetime.abort()
    }
}
