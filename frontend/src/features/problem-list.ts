const browser = document.querySelector<HTMLElement>('#problem-browser')
const form = document.querySelector<HTMLFormElement>('#problem-filters')
const announcement = document.querySelector<HTMLElement>('#problem-announcement')
const errorPanel = document.querySelector<HTMLElement>('#problem-error')

interface RequestDetail {
    elt: HTMLElement
    target: HTMLElement
    xhr: XMLHttpRequest
    pathInfo: { requestPath: string }
}

let pending: XMLHttpRequest | undefined
let clickedRow: string | undefined

function rememberPosition() {
    history.replaceState({ ...history.state, inkPosition: { y: scrollY, row: clickedRow } }, '')
}

browser?.addEventListener('click', event => {
    const link = (event.target as HTMLElement).closest<HTMLAnchorElement>('[data-problem-link]')
    if (link) {
        clickedRow = link.closest('tr')?.id
        rememberPosition()
    }
})

window.addEventListener('pageshow', () => {
    // Browser Back may restore the document from memory or re-fetch its URL.
    const position = history.state?.inkPosition
    if (!position) return
    const row = typeof position.row === 'string' ? document.getElementById(position.row) : null
    row?.querySelector<HTMLElement>('[data-problem-link]')?.focus({ preventScroll: true })
    requestAnimationFrame(() => scrollTo(0, position.y))
})

document.addEventListener('htmx:beforeRequest', raw => {
    const { elt, target, xhr } = (raw as CustomEvent<RequestDetail>).detail
    if (!browser?.contains(elt) || target.id !== 'problem-results') return
    rememberPosition()
    pending = xhr
    target.setAttribute('aria-busy', 'true')
    if (errorPanel) errorPanel.hidden = true
})

document.addEventListener('htmx:beforeSwap', raw => {
    const event = raw as CustomEvent<RequestDetail>
    const { target, xhr } = event.detail
    if (target.id !== 'problem-results' || xhr !== pending) return
    if (xhr.status < 200 || xhr.status >= 300) return
    const response = new DOMParser().parseFromString(xhr.responseText, 'text/html')
    if (!response.getElementById('problem-results')) {
        event.preventDefault()
        // The server may select the legacy shell or redirect to login.
        location.assign(xhr.responseURL)
    }
})

document.addEventListener('htmx:afterSwap', raw => {
    const { elt, xhr } = (raw as CustomEvent<RequestDetail>).detail
    if (elt.id !== 'problem-results' || xhr !== pending) return
    const summary = elt.querySelector<HTMLElement>('#result-summary')
    if (announcement) announcement.textContent = summary?.textContent ?? ''
})

document.addEventListener('htmx:afterSettle', raw => {
    const { elt, xhr } = (raw as CustomEvent<RequestDetail>).detail
    if (elt.id !== 'problem-results' || xhr !== pending) return
    const current = new URL(location.href)
    const order = form?.querySelector<HTMLInputElement>('[name="order"]')
    if (order && current.searchParams.has('order')) order.value = current.searchParams.get('order') ?? ''
    const returnPath = document.querySelector<HTMLInputElement>('.theme-form [name="next"]')
    if (returnPath) returnPath.value = current.pathname + current.search
    if (document.activeElement === document.body) {
        elt.querySelector<HTMLElement>('#result-summary')?.focus()
    }
})

document.addEventListener('htmx:afterRequest', raw => {
    const { xhr, pathInfo } = (raw as CustomEvent<RequestDetail>).detail
    if (xhr !== pending) return
    document.getElementById('problem-results')?.removeAttribute('aria-busy')
    if (!errorPanel || (xhr.status >= 200 && xhr.status < 300)) return
    const errorText = errorPanel.querySelector('span')
    const fullPage = errorPanel.querySelector('a')
    const response = new DOMParser().parseFromString(xhr.responseText, 'text/html')
    const serverMessage = xhr.status === 400 ? response.querySelector('#content-body')?.textContent?.trim() : ''
    if (errorText) errorText.textContent = serverMessage || errorPanel.dataset.loadError || ''
    if (fullPage) fullPage.href = xhr.responseURL || pathInfo.requestPath
    errorPanel.hidden = false
})
