const signals = new Set([
    'aborted', 'internal-error', 'grading-end', 'compile-error', 'test-case', 'grading-begin', 'processing',
])

function snapshotMarkup(section: HTMLElement) {
    const copy = section.cloneNode(true) as HTMLElement
    copy.querySelectorAll('input[name=csrfmiddlewaretoken]').forEach(token => token.removeAttribute('value'))
    return copy.outerHTML
}

export function setupTracker(root: HTMLElement) {
    let result = root.querySelector<HTMLElement>('#ink-submission-result')
    if (!result || !root.dataset.refreshUrl) return () => {}
    const refreshUrl = root.dataset.refreshUrl
    const id = result.dataset.submissionId
    const notice = root.querySelector<HTMLElement>('[data-tracker-notice]')
    const announcement = root.querySelector<HTMLElement>('[data-verdict-announcement]')
    const manual = root.querySelector<HTMLAnchorElement>('[data-refresh-result]')
    const login = root.querySelector<HTMLAnchorElement>('[data-tracker-login]')
    const lifetime = new AbortController()

    let timer = 0
    let reconnectTimer = 0
    let inFlight = false
    let dirty = false
    let stopped = false
    let retryDelay = 2500
    let reconnectDelay = 1000
    let socket: WebSocket | undefined
    let lastEvent = Number(root.dataset.lastEvent)
    const channel = root.dataset.channel

    function schedule(delay: number) {
        clearTimeout(timer)
        if (!stopped && !document.hidden) timer = window.setTimeout(() => void refresh(), delay)
    }

    function showNotice(message = '') {
        if (!notice) return
        notice.textContent = message
        notice.hidden = !message
    }

    function stop() {
        stopped = true
        clearTimeout(timer)
        clearTimeout(reconnectTimer)
        socket?.close(1000)
        lifetime.abort()
    }

    async function refresh() {
        if (stopped || !result) return
        if (inFlight) {
            dirty = true
            return
        }
        inFlight = true
        clearTimeout(timer)
        const timeout = new AbortController()
        const requestTimer = window.setTimeout(() => timeout.abort(), 12000)
        const abort = () => timeout.abort()
        lifetime.signal.addEventListener('abort', abort, { once: true })
        let healthy = false
        try {
            const response = await fetch(refreshUrl, {
                credentials: 'same-origin', cache: 'no-store', signal: timeout.signal,
            })
            if ([401, 403, 404].includes(response.status) || response.redirected) {
                result.hidden = true
                if (manual) manual.hidden = true
                if (login && (response.redirected || response.status === 401)) login.hidden = false
                showNotice(root.dataset.accessEnded)
                stop()
                return
            }
            if (!response.ok) throw new Error('could not refresh')
            const page = new DOMParser().parseFromString(await response.text(), 'text/html')
            const next = page.querySelector<HTMLElement>('#ink-submission-result')
            if (!next || next.dataset.submissionId !== id) {
                if (manual) manual.hidden = false
                showNotice(root.dataset.updateFailed)
                stop()
                return
            }

            healthy = true
            retryDelay = 2500
            showNotice()
            // Preserve the user's expanded groups while comparing snapshots.
            for (const current of result.querySelectorAll<HTMLDetailsElement>('details[id]')) {
                const incoming = page.getElementById(current.id)
                if (incoming instanceof HTMLDetailsElement) incoming.open = current.open
            }
            if (snapshotMarkup(next) === snapshotMarkup(result)) return

            const wasOpen = new Map(Array.from(result.querySelectorAll<HTMLDetailsElement>('details[id]'))
                .map(item => [item.id, item.open]))
            const verdictChanged = next.dataset.state !== result.dataset.state
            const oldComplete = result.dataset.complete
            const scrollPosition = window.scrollY
            const focused = document.activeElement
            const link = focused instanceof HTMLAnchorElement && result.contains(focused)
                ? focused.getAttribute('href') : null
            const replacement = document.importNode(next, true)
            for (const details of replacement.querySelectorAll<HTMLDetailsElement>('details[id]')) {
                const open = wasOpen.get(details.id)
                if (open !== undefined) details.open = open
            }
            result.replaceWith(replacement)
            result = replacement
            if (link !== null) {
                const target = Array.from(result.querySelectorAll('a')).find(anchor => anchor.getAttribute('href') === link)
                const control = target || manual
                control?.focus({ preventScroll: true })
            } else if (focused instanceof HTMLElement && !focused.isConnected) {
                manual?.focus({ preventScroll: true })
            }
            window.scrollTo(0, scrollPosition)
            if (announcement && (verdictChanged || result.dataset.complete !== oldComplete)) {
                announcement.textContent = result.querySelector('[data-verdict-summary]')?.textContent?.trim() || ''
            }
        } catch {
            if (!stopped) {
                showNotice(root.dataset.updateFailed)
                retryDelay = Math.min(retryDelay * 2, 20000)
            }
        } finally {
            clearTimeout(requestTimer)
            lifetime.signal.removeEventListener('abort', abort)
            inFlight = false
            if (!stopped && dirty) {
                dirty = false
                schedule(healthy ? 250 : retryDelay)
            } else if (!stopped && (!healthy ||
                (result.dataset.complete !== '1' && socket?.readyState !== WebSocket.OPEN))) {
                schedule(retryDelay)
            }
        }
    }

    function connect() {
        if (stopped || !root.dataset.socket || !channel || !Number.isFinite(lastEvent) || !window.WebSocket) return
        const target = new URL(root.dataset.socket, location.href)
        if (target.protocol === 'http:') target.protocol = 'ws:'
        if (target.protocol === 'https:') target.protocol = 'wss:'
        try {
            socket = new WebSocket(target)
        } catch {
            return
        }
        socket.addEventListener('open', () => {
            if (!socket || stopped) return
            socket.send(JSON.stringify({ command: 'start-msg', start: lastEvent }))
            socket.send(JSON.stringify({ command: 'set-filter', filter: [channel] }))
            reconnectDelay = 1000
            schedule(0)
        })
        socket.addEventListener('message', event => {
            try {
                const item = JSON.parse(event.data)
                if (item.channel !== channel) return
                if (Number.isFinite(item.id)) lastEvent = Math.max(lastEvent, item.id)
                if (signals.has(item.message?.type)) schedule(250)
            } catch { /* Ignore malformed signals. The server snapshot decides the verdict. */ }
        })
        socket.addEventListener('close', () => {
            if (stopped) return
            socket = undefined
            schedule(250)
            reconnectTimer = window.setTimeout(connect, reconnectDelay)
            reconnectDelay = Math.min(reconnectDelay * 2, 20000)
        })
    }

    manual?.addEventListener('click', event => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || stopped) return
        event.preventDefault()
        schedule(0)
    }, { signal: lifetime.signal })
    document.addEventListener('visibilitychange', () => {
        if (document.hidden) clearTimeout(timer)
        else schedule(0)
    }, { signal: lifetime.signal })

    if (result.dataset.complete !== '1') schedule(retryDelay)
    connect()
    return stop
}
