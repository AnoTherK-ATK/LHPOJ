import { setupPolygon } from './polygon'

interface MarkdownAce {
    edit(element: HTMLElement, options: { mode: string; wrap: boolean; showPrintMargin: boolean }): {
        setTheme(theme: string): void
        setValue(value: string, cursor: number): void
        getValue(): string
        on(event: 'change', listener: () => void): void
        destroy(): void
        textInput: { getElement(): HTMLTextAreaElement }
    }
}

function installMarkdownEditors(root: HTMLElement, signal: AbortSignal) {
    const ace = (window as Window & { ace?: MarkdownAce }).ace
    if (!ace) return
    for (const textarea of root.querySelectorAll<HTMLTextAreaElement>('[data-community-preview] textarea')) {
        if (textarea.disabled || textarea.readOnly) continue
        const label = textarea.labels?.[0]
        const host = document.createElement('div')
        host.className = 'problem-ace-editor'
        textarea.after(host)
        const editor = ace.edit(host, { mode: 'ace/mode/markdown', wrap: true, showPrintMargin: false })
        editor.setValue(textarea.value, -1)
        const input = editor.textInput.getElement()
        input.id = textarea.id + '-ace'
        if (label) label.htmlFor = input.id
        const required = textarea.required
        textarea.required = false
        textarea.hidden = true
        editor.on('change', () => {
            textarea.value = editor.getValue()
            textarea.dispatchEvent(new Event('input', { bubbles: true }))
        })
        const theme = () => editor.setTheme(document.documentElement.classList.contains('dark')
            ? 'ace/theme/twilight' : 'ace/theme/github')
        theme()
        const observer = new MutationObserver(theme)
        observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
        signal.addEventListener('abort', () => {
            observer.disconnect()
            editor.destroy()
            host.remove()
            textarea.hidden = false
            textarea.required = required
            if (label) label.htmlFor = textarea.id
        }, { once: true })
    }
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
        inserted.querySelector<HTMLElement>('input:not([type=hidden]), select, textarea')?.focus()
    }, { signal })
}

function enhanceFields(section: ParentNode, signal: AbortSignal) {
    const template = document.querySelector<HTMLTemplateElement>('[data-remote-field]')
    if (!template) return
    for (const select of section.querySelectorAll<HTMLSelectElement>('select[data-ajax--url]')) {
        if (select.dataset.toolRemote === 'true') continue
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

export function setupTools(root: HTMLElement, signal: AbortSignal) {
    if (root.classList.contains('problem-editor')) installMarkdownEditors(root, signal)
    enhanceFields(root, signal)
    root.querySelectorAll<HTMLElement>('[data-tool-formset]').forEach(fieldset => installFormset(fieldset, signal))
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
