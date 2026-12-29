import { setupPolygon } from './polygon'

interface ProblemPicker {
    select2(options: {
        theme: string
        width: string
        placeholder: string
        allowClear: boolean
        language: Record<string, () => string>
        ajax: {
            url: () => string
            delay: number
            data: (query: { term?: string; page?: number }) => { term: string; page: number }
            processResults: (data: { results: unknown[]; more: boolean }) => {
                results: unknown[]; pagination: { more: boolean }
            }
        }
    } | 'open' | 'destroy'): ProblemPicker
    on(event: string, handler: () => void): ProblemPicker
    off(event: string): ProblemPicker
    removeData(key: string): ProblemPicker
}

function installProblemPicker(select: HTMLSelectElement, signal: AbortSignal) {
    const fieldset = select.closest<HTMLElement>('[data-contest-problems-table]')
    const endpoint = select.getAttribute('data-ajax--url')
    const jquery = (window as Window & {
        jQuery?: { (element: HTMLSelectElement): ProblemPicker; fn: { select2?: unknown } }
    }).jQuery
    if (!fieldset || !endpoint || !jquery?.fn.select2) return false

    const source = fieldset.querySelector<HTMLSelectElement>('[data-cp-source]')
    const widget = jquery(select)
    if (select.classList.contains('select2-hidden-accessible')) widget.select2('destroy')
    select.classList.remove('django-select2', 'django-select2-heavy')
    // Select2 prioritizes widget data attributes over the configuration passed to it.
    const defaults = ['theme', 'placeholder', 'allow-clear', 'ajax--url', 'ajax--delay']
    for (const name of defaults) {
        select.removeAttribute('data-' + name)
        widget.removeData(name)
    }
    if (!Array.from(select.options).some(option => !option.value)) {
        select.add(new Option('', ''), 0)
    }
    const picker = widget.select2({
        theme: 'ink-problem',
        width: '100%',
        placeholder: fieldset.dataset.pickerPlaceholder ?? '',
        allowClear: true,
        language: {
            noResults: () => fieldset.dataset.pickerEmpty ?? '',
            searching: () => fieldset.dataset.pickerSearching ?? '',
            loadingMore: () => fieldset.dataset.pickerLoading ?? '',
            errorLoading: () => fieldset.dataset.pickerFailed ?? '',
        },
        ajax: {
            url: () => source?.value || endpoint,
            delay: 225,
            data: query => ({ term: query.term ?? '', page: query.page ?? 1 }),
            processResults: data => ({ results: data.results, pagination: { more: data.more } }),
        },
    })
    // Select2 emits jQuery change events. Forward its selection events to the form's native listeners.
    picker.on('select2:select.lhpoj select2:unselect.lhpoj', () => {
        select.dispatchEvent(new Event('change', { bubbles: true }))
    })
    signal.addEventListener('abort', () => {
        picker.off('.lhpoj').select2('destroy')
        select.setAttribute('data-ajax--url', endpoint)
    }, { once: true })
    return true
}

function installFormset(fieldset: HTMLElement, signal: AbortSignal) {
    const prefix = fieldset.dataset.toolFormset
    const count = Array.from(fieldset.querySelectorAll<HTMLInputElement>('input[type=hidden]'))
        .find(input => input.name === prefix + '-TOTAL_FORMS')
    const rows = fieldset.querySelector('[data-formset-rows]')
    const template = fieldset.querySelector<HTMLTemplateElement>('[data-formset-template]')
    const add = fieldset.querySelector<HTMLButtonElement>('[data-add-form]')
    const maximum = Number(fieldset.dataset.maxForms)
    if (!count || !rows || !template || !add) return

    add.hidden = false
    add.disabled = Number(count.value) >= maximum
    add.addEventListener('click', () => {
        const index = Number(count.value)
        if (!Number.isSafeInteger(index) || index >= maximum) return
        const row = document.createElement('template')
        row.innerHTML = template.innerHTML.replaceAll('__prefix__', String(index))
        const inserted = row.content.firstElementChild
        if (!inserted) return
        rows.append(inserted)
        count.value = String(index + 1)
        add.disabled = index + 1 >= maximum
        enhanceFields(inserted, signal)
        inserted.querySelectorAll<HTMLButtonElement>('[data-preview-start]').forEach(button => { button.hidden = false })
        const firstField = inserted.querySelector<HTMLElement>('[role=combobox]')
            || inserted.querySelector<HTMLElement>('input:not([type=hidden]), select, textarea')
        firstField?.focus()
    }, { signal })
}

function enhanceFields(section: ParentNode, signal: AbortSignal) {
    const template = document.querySelector<HTMLTemplateElement>('[data-remote-field]')
    if (!template) return
    for (const select of section.querySelectorAll<HTMLSelectElement>('select[data-ajax--url]')) {
        if (select.dataset.toolRemote === 'true') continue
        if (select.matches('[data-cp-row] select[name$="-problem"]') && installProblemPicker(select, signal)) {
            select.dataset.toolRemote = 'true'
            signal.addEventListener('abort', () => { delete select.dataset.toolRemote }, { once: true })
            continue
        }
        if (select.classList.contains('select2-hidden-accessible')) continue
        const remote = template.content.firstElementChild?.cloneNode(true) as HTMLElement | undefined
        const search = remote?.querySelector<HTMLInputElement>('input')
        const button = remote?.querySelector<HTMLButtonElement>('button')
        const status = remote?.querySelector<HTMLElement>('[role=status]')
        const results = remote?.querySelector<HTMLElement>('[data-remote-results]')
        const source = select.getAttribute('data-ajax--url')
        if (!remote || !search || !button || !status || !results || !source) continue
        const endpoint = new URL(source, location.href)
        if (endpoint.origin !== location.origin) continue

        select.dataset.toolRemote = 'true'
        const fieldLabel = select.labels?.[0]?.textContent?.trim()
        if (fieldLabel) search.setAttribute('aria-label', fieldLabel + ' — ' + button.textContent?.trim())
        select.after(remote)
        let latestSearch = 0
        const performSearch = async () => {
            const term = search.value.trim()
            if (!term) return
            const serial = ++latestSearch
            const url = new URL(endpoint)
            url.searchParams.set('term', term)
            results.replaceChildren()
            status.textContent = ''
            status.hidden = true
            try {
                const response = await fetch(url, { signal, credentials: 'same-origin' })
                if (!response.ok || response.redirected) throw new Error('Search unavailable')
                const data = await response.json() as { results: { id: number | string; text: string }[] }
                if (serial !== latestSearch) return
                for (const choice of data.results) {
                    const optionButton = document.createElement('button')
                    optionButton.type = 'button'
                    optionButton.textContent = choice.text
                    optionButton.addEventListener('click', () => {
                        const value = String(choice.id)
                        let option = Array.from(select.options).find(item => item.value === value)
                        if (!option) {
                            option = new Option(choice.text, value)
                            select.add(option)
                        }
                        option.selected = true
                        select.dispatchEvent(new Event('change', { bubbles: true }))
                        select.focus()
                    }, { signal })
                    results.append(optionButton)
                }
                if (!data.results.length) status.textContent = remote.dataset.empty || ''
            } catch {
                if (serial === latestSearch && !signal.aborted) status.textContent = remote.dataset.failed || ''
            } finally {
                status.hidden = !status.textContent
            }
        }
        button.addEventListener('click', () => { void performSearch() }, { signal })
        search.addEventListener('keydown', event => {
            if (event.key === 'Enter') {
                event.preventDefault()
                void performSearch()
            }
        }, { signal })
        signal.addEventListener('abort', () => {
            delete select.dataset.toolRemote
            remote.remove()
        }, { once: true })
    }
}

function setupContestProblemsTable(fieldset: HTMLElement, signal: AbortSignal) {
    const toggle = fieldset.querySelector<HTMLButtonElement>('[data-order-mode-toggle]')
    const tbody = fieldset.querySelector<HTMLElement>('[data-formset-rows]')
    if (!toggle || !tbody) return
    toggle.hidden = false
    let dragMode = false
    let dragged: HTMLTableRowElement | null = null

    const renumber = () => {
        let index = 1
        for (const row of tbody.querySelectorAll<HTMLTableRowElement>('tr[data-cp-row]')) {
            const del = row.querySelector<HTMLInputElement>('input[name$="-DELETE"]')
            const problem = row.querySelector<HTMLSelectElement>('select[name$="-problem"]')
            if (del?.checked || !problem?.value) continue
            const orderInput = row.querySelector<HTMLInputElement>('input[name$="-order"]')
            const badge = row.querySelector<HTMLElement>('.cp-order-badge')
            if (orderInput) orderInput.value = String(index)
            if (badge) badge.textContent = String(index)
            index++
        }
    }

    const applyMode = () => {
        fieldset.classList.toggle('is-dragdrop-mode', dragMode)
        toggle.textContent = dragMode ? (toggle.dataset.manualLabel ?? '') : (toggle.dataset.dragLabel ?? '')
        for (const row of tbody.querySelectorAll<HTMLTableRowElement>('tr[data-cp-row]')) {
            const handle = row.querySelector<HTMLElement>('.cp-drag-handle')
            if (handle) handle.draggable = dragMode
            const orderInput = row.querySelector<HTMLInputElement>('input[name$="-order"]')
            const badge = row.querySelector<HTMLElement>('.cp-order-badge')
            if (orderInput) orderInput.hidden = dragMode
            if (handle) handle.hidden = !dragMode
            if (badge) badge.hidden = !dragMode
        }
        if (dragMode) renumber()
    }

    toggle.addEventListener('click', () => {
        dragMode = !dragMode
        toggle.setAttribute('aria-pressed', String(dragMode))
        if (dragMode) {
            const order = (row: HTMLTableRowElement) => {
                const value = row.querySelector<HTMLInputElement>('input[name$="-order"]')?.value
                return value ? Number(value) : Infinity
            }
            const rows = Array.from(tbody.querySelectorAll<HTMLTableRowElement>('tr[data-cp-row]'))
            tbody.append(...rows.sort((a, b) => order(a) - order(b)))
        }
        applyMode()
    }, { signal })

    tbody.addEventListener('dragstart', event => {
        if (!dragMode) return
        const handle = (event.target as HTMLElement).closest('.cp-drag-handle')
        const row = handle?.closest<HTMLTableRowElement>('tr[data-cp-row]')
        if (!row) return
        dragged = row
        row.classList.add('is-dragging')
        if (event.dataTransfer) {
            event.dataTransfer.effectAllowed = 'move'
            event.dataTransfer.setData('text/plain', '')
        }
    }, { signal })

    tbody.addEventListener('dragover', event => {
        if (!dragMode || !dragged) return
        event.preventDefault()
        const target = (event.target as HTMLElement).closest<HTMLTableRowElement>('tr[data-cp-row]')
        if (!target || target === dragged) return
        const rect = target.getBoundingClientRect()
        const after = event.clientY > rect.top + rect.height / 2
        if (after) target.after(dragged)
        else target.before(dragged)
    }, { signal })

    tbody.addEventListener('dragend', () => {
        if (dragged) dragged.classList.remove('is-dragging')
        dragged = null
        if (dragMode) renumber()
    }, { signal })

    tbody.addEventListener('change', event => {
        const target = event.target as HTMLElement
        if (target.matches('input[name$="-DELETE"]')) {
            const row = target.closest<HTMLTableRowElement>('tr[data-cp-row]')
            row?.classList.toggle('is-marked-delete', (target as HTMLInputElement).checked)
        }
        if (dragMode && target.matches('input[name$="-DELETE"], select[name$="-problem"]')) renumber()
    }, { signal })

    // Re-apply mode when rows are appended.
    fieldset.querySelector('[data-add-form]')?.addEventListener('click', () => {
        requestAnimationFrame(applyMode)
    }, { signal })
}

export function setupTools(root: HTMLElement, signal: AbortSignal) {
    if (root.hasAttribute('data-test-data')) {
        void import('./test-data').then(({ setupTestData }) => {
            if (!signal.aborted) setupTestData(root, signal)
        })
    }
    enhanceFields(root, signal)
    root.querySelectorAll<HTMLElement>('[data-tool-formset]').forEach(fieldset => installFormset(fieldset, signal))
    root.querySelectorAll<HTMLElement>('[data-contest-problems-table]').forEach(fieldset => setupContestProblemsTable(fieldset, signal))
    if (root.querySelector('[data-tool-formset=statements]')) setupPolygon(root, signal)
    const form = root.querySelector('form')
    if (!form) return
    let dirty = false
    function warn(event: BeforeUnloadEvent) {
        if (dirty) event.preventDefault()
    }
    const markDirty = (event: Event) => {
        if ((event.target as HTMLElement).closest('.tool-remote')) return
        if (!dirty) window.addEventListener('beforeunload', warn, { signal })
        dirty = true
    }
    form.addEventListener('input', markDirty, { signal })
    form.addEventListener('change', markDirty, { signal })
    form.addEventListener('submit', () => { dirty = false }, { signal })
}
