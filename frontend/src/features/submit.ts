import type { mountEditor } from './editor'

type SubmitState = 'editing' | 'sending' | 'unconfirmed'
type Editor = ReturnType<typeof mountEditor>

export function setupSubmit(form: HTMLFormElement) {
    const source = form.querySelector<HTMLTextAreaElement>('#id_source')
    const language = form.querySelector<HTMLSelectElement>('#id_language')
    const upload = form.querySelector<HTMLInputElement>('#id_submission_file')
    const feedback = form.querySelector<HTMLElement>('[data-submit-feedback]')
    const errors = form.querySelector<HTMLElement>('[data-submit-errors]')
    const submit = form.querySelector<HTMLButtonElement>('button[type=submit]')
    const importFile = form.querySelector<HTMLInputElement>('[data-import-file]')
    const loadTemplate = form.querySelector<HTMLButtonElement>('[data-load-template]')
    const requirements = form.querySelector<HTMLElement>('[data-file-requirements]')
    const sourceGroup = source?.closest<HTMLElement>('[data-source-input]')
    const uploadGroup = upload?.closest<HTMLElement>('[data-upload-input]')
    if (!source || !language || !upload || !submit || !feedback || !errors) return () => {}

    const submitUnavailable = form.hasAttribute('data-submit-unavailable')
    const languageUnavailable = language.disabled
    const status = feedback.querySelector<HTMLElement>('[role=status]')
    const resume = feedback.querySelector<HTMLButtonElement>('[data-resume-submit]')
    const reconcile = feedback.querySelector<HTMLAnchorElement>('[data-check-submissions]')
    const signIn = feedback.querySelector<HTMLAnchorElement>('[data-sign-in-again]')
    let editor: Editor | undefined
    let editorState: 'idle' | 'loading' | 'ready' | 'failed' = 'idle'
    let state: SubmitState = 'editing'
    let post: AbortController | undefined
    let templateRequest = 0
    const lifetime = new AbortController()
    const listen = { signal: lifetime.signal }

    function report(message: string, options: { unknown?: boolean; login?: boolean; focus?: boolean } = {}) {
        if (!feedback) return
        feedback.hidden = !message
        if (status) status.textContent = message
        if (resume) resume.hidden = !options.unknown
        if (reconcile) reconcile.hidden = !options.unknown
        if (signIn) signIn.hidden = !options.login
        if (options.focus) feedback.focus()
    }

    function setState(next: SubmitState) {
        state = next
        if (submit) submit.disabled = submitUnavailable || next !== 'editing'
        if (language) language.disabled = languageUnavailable || next === 'sending'
        if (source) source.readOnly = next === 'sending'
        editor?.setReadOnly(next === 'sending')
        form.setAttribute('aria-busy', String(next === 'sending'))
    }

    function setSource(value: string) {
        if (editor) editor.setText(value)
        else if (source) source.value = value
    }

    function saveTemplate() {
        if (!source || !language?.value || source.disabled || form.dataset.otherSource === '1' || state === 'sending') return
        try {
            if (source.value.length > 65536) {
                report(form.dataset.sourceLong || '')
                return
            }
            localStorage.setItem('submit:' + language.value, source.value)
            report(form.dataset.templateSaved || '')
        } catch { report(form.dataset.templateUnavailable || '') }
    }

    function updateLanguage() {
        if (!language || !source || !upload) return
        const option = language.selectedOptions[0]
        const fileOnly = option?.dataset.fileOnly === '1'
        const extension = option?.dataset.extension
        if (sourceGroup) sourceGroup.hidden = fileOnly
        if (uploadGroup) uploadGroup.hidden = !fileOnly
        upload.required = fileOnly
        upload.disabled = !fileOnly
        upload.accept = fileOnly && extension ? '.' + extension : ''
        if (requirements) {
            requirements.textContent = fileOnly && extension && option?.dataset.fileLimit
                ? (requirements.dataset.message || '').replace('__EXT__', extension)
                    .replace('__LIMIT__', option.dataset.fileLimit)
                : ''
        }
        source.disabled = fileOnly
        upload.value = ''
        editor?.setVisible(!fileOnly)
        void editor?.setLanguage(option?.dataset.language || '')
        templateRequest += 1
    }

    async function startEditor(focus: boolean) {
        if (!source || source.disabled || editorState !== 'idle') return
        editorState = 'loading'
        try {
            const module = await import('./editor')
            if (lifetime.signal.aborted || !source.isConnected) return
            editor = module.mountEditor(source, { chooseFile: () => importFile?.click(), saveTemplate })
            editorState = 'ready'
            editor.setVisible(!source.disabled)
            editor.setReadOnly(state === 'sending')
            void editor.setLanguage(language?.selectedOptions[0]?.dataset.language || '')
            if (focus && document.activeElement === source) editor.focus()
        } catch { editorState = 'failed' }
    }

    source.addEventListener('focus', () => void startEditor(true), listen)
    source.addEventListener('input', () => { errors.hidden = true }, listen)
    source.addEventListener('keydown', event => {
        if (!(event.ctrlKey || event.metaKey)) return
        if (event.key.toLowerCase() === 's') {
            event.preventDefault()
            saveTemplate()
        } else if (event.key.toLowerCase() === 'o') {
            event.preventDefault()
            importFile?.click()
        }
    }, listen)
    language.addEventListener('change', updateLanguage, listen)
    updateLanguage()

    async function readSourceFile(file: File) {
        if (!source || source.disabled || state === 'sending') return
        if (file.size > 4 * 65536) {
            report(form.dataset.sourceLong || '', { focus: true })
            return
        }
        const before = source.value
        const lang = language?.value
        try {
            const text = await file.text()
            if (lifetime.signal.aborted || source.disabled || source.value !== before ||
                language?.value !== lang || state !== 'editing') return
            if (text.length > 65536) report(form.dataset.sourceLong || '', { focus: true })
            else setSource(text)
        } catch { report(form.dataset.fileInvalid || '', { focus: true }) }
    }

    if (importFile) {
        const importLabel = importFile.closest('label')
        if (importLabel) importLabel.hidden = false
        importFile.addEventListener('change', () => {
            const file = importFile.files?.[0]
            if (file) void readSourceFile(file)
            importFile.value = ''
        }, listen)
        sourceGroup?.addEventListener('dragover', event => {
            if (event instanceof DragEvent && event.dataTransfer?.types.includes('Files')) event.preventDefault()
        }, listen)
        sourceGroup?.addEventListener('drop', event => {
            if (!(event instanceof DragEvent)) return
            const file = event.dataTransfer?.files[0]
            if (file) {
                event.preventDefault()
                void readSourceFile(file)
            }
        }, listen)
    }

    if (loadTemplate && !languageUnavailable) {
        loadTemplate.hidden = false
        loadTemplate.addEventListener('click', async () => {
            // An explicit load still leaves any current solution untouched.
            if (source.disabled || state !== 'editing') return
            if (source.value) {
                report(form.dataset.templateInUse || '')
                source.focus()
                editor?.focus()
                return
            }
            const request = ++templateRequest
            const key = language.value
            try {
                let value: string | null = null
                try { value = localStorage.getItem('submit:' + key) } catch { /* Use the server template. */ }
                if (value === null) {
                    const url = new URL(form.dataset.templateUrl || '', location.href)
                    url.searchParams.set('id', key)
                    const response = await fetch(url, { signal: lifetime.signal, credentials: 'same-origin' })
                    if (!response.ok || response.redirected) throw new Error('template unavailable')
                    value = await response.text()
                }
                if (request === templateRequest && state === 'editing' && source.value === '' && !source.disabled) {
                    setSource(value)
                }
            } catch {
                if (request === templateRequest && !lifetime.signal.aborted) report(form.dataset.templateUnavailable || '')
            }
        }, listen)
    }

    resume?.addEventListener('click', () => {
        delete form.dataset.submissionUnconfirmed
        setState('editing')
        report('')
        if (!source.disabled) editor ? editor.focus() : source.focus()
        else upload.focus()
    }, listen)

    if (form.dataset.submissionUnconfirmed === 'true') {
        setState('unconfirmed')
        report(form.dataset.unknown || '', { unknown: true })
    }

    form.addEventListener('submit', async event => {
        event.preventDefault()
        if (submitUnavailable || state !== 'editing') return
        errors.hidden = true
        if (!source.disabled && source.value.length > 65536) {
            report(form.dataset.sourceLong || '', { focus: true })
            return
        }
        const file = upload.disabled ? undefined : upload.files?.[0]
        const option = language.selectedOptions[0]
        if (file) {
            const maxSize = Number(option?.dataset.fileLimit) * 1024 * 1024
            const ext = option?.dataset.extension?.toLowerCase()
            if ((ext && !file.name.toLowerCase().endsWith('.' + ext)) || file.size > maxSize) {
                report(form.dataset.fileInvalid || '', { focus: true })
                return
            }
        }

        const payload = new FormData(form)
        const action = new URL(form.action)
        action.hash = ''
        setState('sending')
        report(form.dataset.submitting || '')
        const request = new AbortController()
        post = request
        const timer = window.setTimeout(() => request.abort(), 30000)
        try {
            const response = await fetch(action, {
                method: 'POST', body: payload, credentials: 'same-origin', redirect: 'follow', signal: request.signal,
            })
            const finalUrl = new URL(response.url || action.href)
            if (finalUrl.origin !== location.origin) throw new Error('unexpected response')
            const page = new DOMParser().parseFromString(await response.text(), 'text/html')
            if (lifetime.signal.aborted) return
            if (response.ok && response.redirected && page.querySelector('[data-submission-tracker] [data-submission-id]')) {
                location.assign(finalUrl.href)
                return
            }
            const formErrors = page.querySelector('[data-submit-errors]:not([hidden])')
            if (formErrors && !response.redirected) {
                errors.replaceChildren(...Array.from(formErrors.childNodes, node => document.importNode(node, true)))
                errors.hidden = false
                setState('editing')
                report('')
                errors.focus()
                return
            }
            const loginPath = new URL(form.dataset.loginUrl || '', location.href).pathname
            if (response.redirected && finalUrl.pathname === loginPath) {
                setState('unconfirmed')
                report(form.dataset.expired || '', { unknown: true, login: true, focus: true })
                return
            }
            if ([400, 403, 404, 409, 413, 429].includes(response.status) ||
                (!response.redirected && response.ok && !page.querySelector('[data-ink-submit]'))) {
                const message = page.querySelector('#content-body')?.textContent?.trim()
                    || page.querySelector('h1')?.textContent?.trim()
                setState('editing')
                report(message || form.dataset.rejected || '', { focus: true })
                return
            }
            throw new Error('unconfirmed submission')
        } catch {
            if (!lifetime.signal.aborted) {
                setState('unconfirmed')
                report(form.dataset.unknown || '', { unknown: true, focus: true })
            }
        } finally {
            clearTimeout(timer)
            post = undefined
        }
    }, listen)

    return () => {
        if (state !== 'editing') form.dataset.submissionUnconfirmed = 'true'
        lifetime.abort()
        post?.abort()
        editor?.destroy()
    }
}
