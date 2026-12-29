export function setupPolygon(root: HTMLElement, signal: AbortSignal) {
    const file = root.querySelector<HTMLInputElement>('input[type=file][name=package]')
    const mappings = root.querySelector<HTMLElement>('[data-tool-formset=statements]')
    const rows = mappings?.querySelector<HTMLElement>('[data-formset-rows]')
    const total = mappings?.querySelector<HTMLInputElement>('input[name=statements-TOTAL_FORMS]')
    const add = mappings?.querySelector<HTMLButtonElement>('[data-add-form]')
    const info = document.querySelector<HTMLElement>('[data-polygon-info]')
    const status = document.querySelector<HTMLElement>('[data-polygon-status]')
    const tutorial = root.querySelector<HTMLInputElement>('input[name=main_tutorial_language]')
    if (!file || !rows || !total || !add || !info || !status || !tutorial) return

    file.addEventListener('change', async () => {
        const selected = file.files?.[0]
        if (!selected) return
        const submit = file.form?.querySelector<HTMLButtonElement>('button[type=submit]')
        if (submit) submit.disabled = true
        status.hidden = true
        try {
            const { default: zip } = await import('jszip')
            const archive = await zip.loadAsync(await selected.arrayBuffer())
            const manifest = await archive.file('problem.xml')?.async('string')
            if (!manifest) throw new Error('Missing manifest')
            const xml = new DOMParser().parseFromString(manifest, 'text/xml')
            const statements = Array.from(xml.querySelectorAll('statement[type="application/x-tex"]'))
            if (!statements.length || statements.length > 32 || xml.querySelector('parsererror')) {
                throw new Error('Invalid manifest')
            }
            const known = new Map<string, string>()
            for (const row of rows.children) {
                const from = row.querySelector<HTMLInputElement>('input[name$="-polygon_language"]')
                const to = row.querySelector<HTMLSelectElement>('select[name$="-site_language"]')
                if (from?.value && to?.value) known.set(from.value, to.value)
            }
            const tutorialLanguages: string[] = []
            for (const statement of statements) {
                const from = statement.getAttribute('language') || ''
                const properties = statement.getAttribute('path')?.replace(/problem\.tex$/, 'problem-properties.json')
                const raw = properties && await archive.file(properties)?.async('string')
                if (raw && JSON.parse(raw).tutorial) tutorialLanguages.push(from)
            }
            if (signal.aborted || file.files?.[0] !== selected) return
            rows.replaceChildren()
            total.value = '0'
            add.disabled = false
            const siteLanguage = document.documentElement.lang
            for (const statement of statements.length > 1 ? statements : []) {
                add.click()
                const row = rows.lastElementChild
                const from = row?.querySelector<HTMLInputElement>('input[name$="-polygon_language"]')
                const to = row?.querySelector<HTMLSelectElement>('select[name$="-site_language"]')
                const value = statement.getAttribute('language') || ''
                if (from) from.value = value
                if (to) {
                    const fallback = ({ english: 'en', vietnamese: 'vi' } as Record<string, string>)[value] || siteLanguage
                    to.value = known.get(value) || fallback
                }
            }
            const choices = document.createElement('datalist')
            choices.id = 'polygon-tutorial-languages'
            tutorialLanguages.forEach(language => { choices.append(new Option(language, language)) })
            document.getElementById(choices.id)?.remove()
            tutorial.after(choices)
            tutorial.setAttribute('list', choices.id)
        } catch {
            if (file.files?.[0] === selected) {
                status.textContent = info.dataset.languageError || ''
                status.hidden = false
                file.value = ''
            }
        } finally {
            if (submit && (!file.files?.[0] || file.files[0] === selected)) submit.disabled = false
        }
    }, { signal })
}
