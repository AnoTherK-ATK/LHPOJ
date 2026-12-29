const browser = document.querySelector<HTMLElement>('#problem-browser')
const form = document.querySelector<HTMLFormElement>('#problem-filters')
const announcement = document.querySelector<HTMLElement>('#problem-announcement')
const errorPanel = document.querySelector<HTMLElement>('#problem-error')

const advancedFilters = form?.querySelector<HTMLDetailsElement>('[data-advanced-filters]')
const advancedCount = advancedFilters?.querySelector<HTMLElement>('[data-advanced-count]')
function updateAdvancedCount() {
    if (!advancedFilters || !advancedCount) return
    const checked = advancedFilters.querySelectorAll('input[type="checkbox"]:checked').length
    const bounds = Array.from(advancedFilters.querySelectorAll<HTMLInputElement>('input[name="point_start"], input[name="point_end"]'))
        .filter(input => input.value.trim() !== '').length
    const count = checked + bounds
    advancedCount.textContent = String(count)
    advancedCount.hidden = count === 0
    if (count) advancedFilters.open = true
}
advancedFilters?.addEventListener('input', updateAdvancedCount)
advancedFilters?.addEventListener('change', updateAdvancedCount)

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
    if (order) {
        order.disabled = !current.searchParams.has('order')
        order.value = current.searchParams.get('order') ?? ''
    }
    if (document.activeElement === document.body) {
        elt.querySelector<HTMLElement>('#result-summary')?.focus()
    }
})

// Problem Types modal (PROB-07)
const typesModal = document.querySelector<HTMLDialogElement>('[data-types-modal]')
const openTypesButton = document.querySelector<HTMLButtonElement>('[data-open-types-modal]')
const typesCount = document.querySelector<HTMLElement>('[data-types-count]')
if (typesModal && openTypesButton) {
    const searchInput = typesModal.querySelector<HTMLInputElement>('[data-types-search]')
    const options = Array.from(typesModal.querySelectorAll<HTMLElement>('[data-type-label]'))
    const selectedStrip = typesModal.querySelector<HTMLElement>('[data-types-selected]')
    const summaryLabel = typesModal.querySelector<HTMLElement>('[data-types-summary]')
    const updateCount = () => {
        const checkedBoxes = Array.from(typesModal.querySelectorAll<HTMLInputElement>('input[name="type"]:checked'))
        if (typesCount) {
            typesCount.textContent = String(checkedBoxes.length)
            typesCount.hidden = checkedBoxes.length === 0
        }
        if (summaryLabel) {
            const mode = typesModal.querySelector('input[name="type_mode"]:checked + span')?.textContent?.trim() ?? ''
            summaryLabel.textContent = checkedBoxes.length ? `${checkedBoxes.length} (${mode})` : ''
        }
        if (selectedStrip) {
            selectedStrip.replaceChildren()
            for (const box of checkedBoxes) {
                const chip = box.closest<HTMLElement>('[data-type-name]')
                const pill = document.createElement('button')
                pill.type = 'button'
                pill.className = 'type-selected-pill'
                pill.textContent = `${chip?.dataset.typeName ?? box.value} ×`
                pill.addEventListener('click', () => {
                    box.checked = false
                    updateCount()
                })
                selectedStrip.append(pill)
            }
            selectedStrip.hidden = checkedBoxes.length === 0
        }
    }
    openTypesButton.addEventListener('click', () => {
        if (typeof typesModal.showModal === 'function') typesModal.showModal()
        else typesModal.setAttribute('open', '')
        searchInput?.focus()
    })
    typesModal.querySelector('[data-close-types-modal]')?.addEventListener('click', () => {
        if (typeof typesModal.close === 'function') typesModal.close()
        else typesModal.removeAttribute('open')
    })
    typesModal.addEventListener('click', event => {
        if (event.target === typesModal && typeof typesModal.close === 'function') typesModal.close()
    })
    searchInput?.addEventListener('input', () => {
        const needle = searchInput.value.trim().toLowerCase()
        for (const option of options) {
            const hay = option.dataset.typeLabel ?? ''
            option.hidden = !!needle && !hay.includes(needle)
        }
    })
    typesModal.querySelector('[data-select-visible-types]')?.addEventListener('click', () => {
        for (const option of options) {
            if (option.hidden) continue
            const box = option.querySelector<HTMLInputElement>('input[name="type"]')
            if (box) box.checked = true
        }
        updateCount()
    })
    typesModal.querySelector('[data-clear-types]')?.addEventListener('click', () => {
        typesModal.querySelectorAll<HTMLInputElement>('input[name="type"]').forEach(box => { box.checked = false })
        updateCount()
    })
    typesModal.addEventListener('change', updateCount)
    typesModal.querySelector('[data-apply-types]')?.addEventListener('click', () => {
        updateCount()
        if (typeof typesModal.close === 'function') typesModal.close()
        else typesModal.removeAttribute('open')
        form?.requestSubmit()
    })
    updateCount()
}

// Dual-handle point range slider (PROB-04)
const sliderRoot = document.querySelector<HTMLElement>('[data-point-slider]')
if (sliderRoot) {
    const minVal = Number(sliderRoot.dataset.min ?? 0)
    const maxVal = Number(sliderRoot.dataset.max ?? 100)
    const rangeMin = sliderRoot.querySelector<HTMLInputElement>('[data-range-min]')
    const rangeMax = sliderRoot.querySelector<HTMLInputElement>('[data-range-max]')
    const inputMin = sliderRoot.querySelector<HTMLInputElement>('input[name="point_start"]')
    const inputMax = sliderRoot.querySelector<HTMLInputElement>('input[name="point_end"]')
    const fill = sliderRoot.querySelector<HTMLElement>('[data-range-fill]')
    const readout = sliderRoot.querySelector<HTMLElement>('[data-point-readout]')
    const span = maxVal > minVal ? maxVal - minVal : 1
    const formatNum = (n: number) => Number.isInteger(n) ? String(n) : String(Math.round(n * 100) / 100)

    const syncVisual = (lo: number, hi: number) => {
        const startPct = Math.max(0, Math.min(100, ((lo - minVal) / span) * 100))
        const endPct = Math.max(0, Math.min(100, ((hi - minVal) / span) * 100))
        if (fill) {
            fill.style.insetInlineStart = `${startPct}%`
            fill.style.width = `${Math.max(0, endPct - startPct)}%`
        }
        if (readout) readout.textContent = `${formatNum(lo)} – ${formatNum(hi)}`
    }

    if (rangeMin && rangeMax && inputMin && inputMax) {
        const updateFromSliders = (changed: 'min' | 'max') => {
            let lo = Number(rangeMin.value)
            let hi = Number(rangeMax.value)
            if (lo > hi) {
                if (changed === 'min') hi = lo
                else lo = hi
                rangeMin.value = String(lo)
                rangeMax.value = String(hi)
            }
            inputMin.value = lo <= minVal ? '' : formatNum(lo)
            inputMax.value = hi >= maxVal ? '' : formatNum(hi)
            syncVisual(lo, hi)
        }
        rangeMin.addEventListener('input', () => updateFromSliders('min'))
        rangeMax.addEventListener('input', () => updateFromSliders('max'))
        syncVisual(Number(rangeMin.value), Number(rangeMax.value))
    }
}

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
