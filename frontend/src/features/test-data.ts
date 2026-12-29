type TestPair = { input: string; output: string }
type TestField = HTMLInputElement | HTMLSelectElement

function pairFiles(files: string[]): TestPair[] {
    const candidates = new Map<string, { inputs: string[]; outputs: string[] }>()
    const collator = new Intl.Collator(undefined, { numeric: true })
    for (const path of files) {
        const slash = path.lastIndexOf('/') + 1
        const folder = path.slice(0, slash)
        const name = path.slice(slash)
        const suffix = /^(.*?)\.(in|inp|out|ok|ans|a)$/i.exec(name)
        const prefix = /^(input|output)[._-]?(.*\d)$/i.exec(name)
        let stem: string
        let input: boolean
        if (suffix) {
            stem = suffix[1]
            input = /^(in|inp)$/i.test(suffix[2])
        } else if (prefix) {
            stem = prefix[2]
            input = prefix[1].toLowerCase() === 'input'
        } else if (/^(in|inp|out|ok|ans)$/i.test(name)) {
            stem = ''
            input = /^(in|inp)$/i.test(name)
        } else if (name && /\d$/.test(name)) {
            stem = name
            input = true
        } else {
            continue
        }
        const key = folder + stem
        const pair = candidates.get(key) ?? { inputs: [], outputs: [] }
        candidates.set(key, pair)
        const side = input ? pair.inputs : pair.outputs
        side.push(path)
    }
    return Array.from(candidates.values())
        .filter(({ inputs, outputs }) => inputs.length === 1 && outputs.length === 1)
        .map(({ inputs, outputs }) => ({ input: inputs[0], output: outputs[0] }))
        .sort((a, b) => collator.compare(a.input, b.input))
}

function rowField(row: Element, name: string) {
    return row.querySelector<TestField>(`[name$="-${name}"]`)!
}

function setupJudgeSettings(root: HTMLElement, signal: AbortSignal) {
    const field = (name: string) => root.querySelector<TestField>(`[name="problem-data-${name}"]`)!
    const show = (name: string, visible: boolean) => {
        const wrapper = field(name).closest<HTMLElement>('[data-field-name]')
        if (wrapper) wrapper.hidden = !visible && !wrapper.querySelector('.errorlist')
    }
    const update = () => {
        const grader = field('grader').value
        const fileIO = grader === 'standard' && field('io_method').value === 'file'
        const checker = field('checker').value
        show('io_method', grader === 'standard')
        show('io_input_file', fileIO)
        show('io_output_file', fileIO)
        show('custom_grader', grader === 'interactive' || grader === 'signature')
        show('custom_header', grader === 'signature')
        show('grader_args', grader === 'signature')
        show('precision', checker.startsWith('floats'))
        show('custom_checker', checker === 'bridged')
        show('checker_type', checker === 'bridged')
        show('treat_checker_points_as_percentage', checker === 'bridged' && field('checker_type').value === 'testlib')
        show('checker_args', checker === 'bridged' || checker.startsWith('floats'))
    }
    for (const name of ['grader', 'io_method', 'checker', 'checker_type']) {
        field(name).addEventListener('change', update, { signal })
    }
    update()
}

export function setupTestData(root: HTMLElement, signal: AbortSignal) {
    const listen = { signal }
    const form = root.querySelector('form')!
    const table = root.querySelector<HTMLElement>('[data-test-cases]')!
    const body = table.querySelector<HTMLTableSectionElement>('[data-test-rows]')!
    const template = table.querySelector<HTMLTemplateElement>('[data-test-template]')!
    const count = form.querySelector<HTMLInputElement>('[name="cases-TOTAL_FORMS"]')!
    const maximum = Number(table.dataset.maxForms)
    const empty = table.querySelector<HTMLElement>('[data-test-empty]')!
    const archive = form.querySelector<HTMLInputElement>('input[name="problem-data-zipfile"]')!
    const clear = form.querySelector<HTMLInputElement>('input[name="problem-data-zipfile-clear"]')
    const status = root.querySelector<HTMLElement>('[data-test-status]')!
    const importer = root.querySelector<HTMLButtonElement>('[data-test-import]')!
    const listing = root.querySelector<HTMLElement>('[data-test-file-list]')!
    const datalist = root.querySelector<HTMLDataListElement>('#test-package-files')!
    const builder = root.querySelector<HTMLElement>('[data-test-build]')!
    const build = root.querySelector<HTMLButtonElement>('[data-test-build-button]')!
    const save = root.querySelector<HTMLButtonElement>('button[type=submit]')!
    const deleteAll = table.querySelector<HTMLInputElement>('[data-test-delete-all]')!
    const originalFiles = JSON.parse(root.querySelector('[data-test-files]')?.textContent || '[]') as string[]
    let available = new Set<string>()
    let pairs: TestPair[] = []
    let archiveRevision = 0
    let selected: File[] = []

    const rows = () => Array.from(body.rows)
    const deleted = (row: Element) => (rowField(row, 'DELETE') as HTMLInputElement).checked
    const kind = (row: Element) => rowField(row, 'type').value
    const notify = (key: string, error = false) => {
        status.hidden = !key
        status.textContent = root.dataset[key] ?? ''
        status.classList.toggle('notice', error)
    }
    const dirty = () => form.dispatchEvent(new Event('change', { bubbles: true }))
    const update = () => {
        let inBatch = false
        for (const row of rows()) {
            const type = kind(row)
            row.dataset.kind = type
            row.classList.toggle('is-marked-delete', deleted(row))
            row.classList.toggle('is-in-batch', type === 'C' && inBatch)
            row.querySelectorAll<HTMLElement>('[data-test-file]').forEach(wrapper => {
                wrapper.hidden = type !== 'C' && !wrapper.querySelector('.errorlist')
                const file = wrapper.querySelector<HTMLInputElement>('input')!
                file.classList.toggle('is-missing-file', Boolean(file.value && available.size && !available.has(file.value)))
            })
            row.querySelectorAll<HTMLElement>('[data-test-points]').forEach(wrapper => {
                wrapper.hidden = (type === 'E' || (type === 'C' && inBatch)) && !wrapper.querySelector('.errorlist')
            })
            if (!deleted(row)) {
                if (type === 'S') inBatch = true
                if (type === 'E') inBatch = false
            }
        }
        empty.hidden = body.rows.length > 0
        const marked = rows().filter(deleted).length
        deleteAll.hidden = !body.rows.length
        deleteAll.checked = marked > 0 && marked === body.rows.length
        deleteAll.indeterminate = marked > 0 && marked < body.rows.length
        table.querySelectorAll<HTMLButtonElement>('[data-test-add], [data-test-insert]').forEach(button => {
            button.disabled = Number(count.value) + (button.dataset.testAdd === 'batch' ? 3 : 1) > maximum
        })
    }
    const updateFiles = (files: string[]) => {
        available = new Set(files.filter(path => !path.endsWith('/')))
        pairs = pairFiles([...available])
        const names = [...available].sort(new Intl.Collator(undefined, { numeric: true }).compare)
        datalist.replaceChildren(...names.map(name => new Option(name, name)))
        const list = listing.querySelector('ul')!
        list.replaceChildren(...names.map(name => {
            const item = document.createElement('li')
            item.textContent = name
            return item
        }))
        listing.querySelector('summary span')!.textContent = String(names.length)
        listing.hidden = !names.length
        importer.hidden = !names.length
        update()
    }
    const renumber = () => {
        rows().forEach((row, index) => { rowField(row, 'order').value = String(index + 1) })
        dirty()
        update()
    }
    const sortByOrder = () => {
        body.append(...rows().sort((a, b) => Number(rowField(a, 'order').value) - Number(rowField(b, 'order').value)))
    }
    const addRow = (type = 'C', pair?: TestPair, after?: HTMLTableRowElement) => {
        const index = Number(count.value)
        const content = document.createElement('template')
        content.innerHTML = template.innerHTML.replaceAll('__prefix__', String(index))
        const row = content.content.querySelector<HTMLTableRowElement>('[data-test-row]')!
        rowField(row, 'type').value = type
        if (type !== 'E') rowField(row, 'points').value = '1'
        if (pair) {
            rowField(row, 'input_file').value = pair.input
            rowField(row, 'output_file').value = pair.output
        }
        row.querySelector<HTMLElement>('[data-test-controls]')!.hidden = false
        if (after) after.after(row)
        else body.append(row)
        count.value = String(index + 1)
        return row
    }

    root.querySelectorAll<HTMLElement>('[data-test-controls]').forEach(control => { control.hidden = false })
    root.addEventListener('click', event => {
        const button = (event.target as HTMLElement).closest<HTMLButtonElement>('button')
        if (!button) return
        const row = button.closest<HTMLTableRowElement>('[data-test-row]')
        if (button.matches('[data-test-add], [data-test-insert]')) {
            sortByOrder()
            const isBatch = button.dataset.testAdd === 'batch'
            const added = isBatch ? addRow('S') : addRow('C', undefined, row ?? undefined)
            if (isBatch) {
                rowField(addRow(), 'points').value = ''
                addRow('E')
            }
            renumber()
            rowField(added, isBatch ? 'points' : 'input_file').focus()
        } else if (row && button.dataset.testMove) {
            sortByOrder()
            const previous = button.dataset.testMove === '-1'
            const sibling = previous ? row.previousElementSibling : row.nextElementSibling
            if (sibling) {
                if (previous) sibling.before(row)
                else sibling.after(row)
                renumber()
                button.focus()
            }
        }
    }, listen)
    deleteAll.addEventListener('change', () => {
        for (const row of rows()) (rowField(row, 'DELETE') as HTMLInputElement).checked = deleteAll.checked
        update()
    }, listen)
    let dragged: HTMLTableRowElement | null = null
    body.addEventListener('dragstart', event => {
        if (!(event.target as HTMLElement).closest('[data-test-drag]') || !event.dataTransfer) return
        dragged = (event.target as HTMLElement).closest('tr')
        if (!dragged) return
        event.dataTransfer.effectAllowed = 'move'
        event.dataTransfer.setData('text/plain', '')
        dragged.classList.add('is-dragging')
    }, listen)
    body.addEventListener('dragover', event => {
        const row = (event.target as HTMLElement).closest('tr')
        if (!dragged || !row || row === dragged) return
        event.preventDefault()
        const rect = row.getBoundingClientRect()
        if (event.clientY < rect.top + rect.height / 2) row.before(dragged)
        else row.after(dragged)
    }, listen)
    body.addEventListener('dragend', () => {
        if (!dragged) return
        dragged.classList.remove('is-dragging')
        dragged = null
        renumber()
    }, listen)
    body.addEventListener('change', event => {
        const target = event.target as TestField
        const row = target.closest<HTMLTableRowElement>('[data-test-row]')
        if (!row) return
        if (target.name.endsWith('-order') && target.value !== '') {
            sortByOrder()
            target.focus()
        }
        if (target.name.endsWith('-input_file') || target.name.endsWith('-output_file')) {
            const fromInput = target.name.endsWith('-input_file')
            const other = rowField(row, fromInput ? 'output_file' : 'input_file')
            const match = pairs.find(pair => (fromInput ? pair.input : pair.output) === target.value)
            if (match && !other.value) other.value = fromInput ? match.output : match.input
        }
        update()
    }, listen)
    importer.addEventListener('click', () => {
        const existing = new Set(rows().filter(row => kind(row) === 'C' && !deleted(row))
            .flatMap(row => [rowField(row, 'input_file').value, rowField(row, 'output_file').value]))
        const additions = pairs.filter(pair => !existing.has(pair.input) && !existing.has(pair.output))
        if (!additions.length) return notify('importEmpty', true)
        if (Number(count.value) + additions.length > maximum) return notify('importLimit', true)
        sortByOrder()
        // Close an existing implicit final batch before appending independent cases.
        let inBatch = false
        for (const row of rows()) {
            if (!deleted(row) && kind(row) !== 'C') inBatch = kind(row) === 'S'
        }
        if (inBatch && Number(count.value) + additions.length >= maximum) return notify('importLimit', true)
        if (inBatch) addRow('E')
        const first = addRow('C', additions[0])
        for (const pair of additions.slice(1)) addRow('C', pair)
        renumber()
        notify('importSuccess')
        rowField(first, 'input_file').focus()
    }, listen)

    archive.addEventListener('change', async () => {
        const revision = ++archiveRevision
        const file = archive.files?.[0]
        if (file && clear) clear.checked = false
        if (!file) {
            notify('')
            updateFiles(clear?.checked ? [] : originalFiles)
            return
        }
        updateFiles([])
        notify('')
        try {
            const { default: JSZip } = await import('jszip')
            const zip = await JSZip.loadAsync(file)
            if (signal.aborted || revision !== archiveRevision) return
            updateFiles(Object.values(zip.files).filter(entry => !entry.dir).map(entry => entry.unsafeOriginalName ?? entry.name))
            notify('packageReady')
        } catch {
            if (!signal.aborted && revision === archiveRevision) notify('zipError', true)
        }
    }, listen)
    clear?.addEventListener('change', () => {
        if (clear.checked) archive.value = ''
        archive.dispatchEvent(new Event('change', { bubbles: true }))
    }, listen)

    if (typeof DataTransfer !== 'undefined') {
        builder.hidden = false
        const drop = builder.querySelector<HTMLElement>('[data-test-drop]')!
        const inputs = builder.querySelectorAll<HTMLInputElement>('[data-test-pick]')
        const selectFiles = (files: File[], input?: HTMLInputElement) => {
            if (!files.length) return
            selected = files
            inputs.forEach(other => { if (other !== input) other.value = '' })
            build.disabled = false
            drop.textContent = files.map(file => file.name).join(', ')
        }
        for (const input of inputs) {
            input.addEventListener('change', () => {
                selectFiles(Array.from(input.files ?? []), input)
            }, listen)
        }
        drop.addEventListener('dragover', event => {
            event.preventDefault()
            drop.classList.add('is-dragging')
        }, listen)
        drop.addEventListener('dragleave', () => drop.classList.remove('is-dragging'), listen)
        drop.addEventListener('drop', event => {
            event.preventDefault()
            drop.classList.remove('is-dragging')
            selectFiles(Array.from(event.dataTransfer?.files ?? []))
        }, listen)
        build.addEventListener('click', async () => {
            const picked = selected
            const revision = archiveRevision
            build.disabled = true
            save.disabled = true
            try {
                const { default: JSZip } = await import('jszip')
                const zip = new JSZip()
                for (const file of picked) {
                    const path = file.webkitRelativePath.replace(/^[^/]+\//, '') || file.name
                    zip.file(path, file)
                }
                const blob = await zip.generateAsync({ type: 'blob', compression: 'DEFLATE' })
                if (signal.aborted || revision !== archiveRevision || picked !== selected) return
                const transfer = new DataTransfer()
                transfer.items.add(new File([blob], 'tests.zip', { type: 'application/zip' }))
                archive.files = transfer.files
                archive.dispatchEvent(new Event('change', { bubbles: true }))
            } catch {
                if (!signal.aborted) notify('buildError', true)
            } finally {
                save.disabled = false
                build.disabled = !selected.length
            }
        }, listen)
    }
    setupJudgeSettings(root, signal)
    updateFiles(clear?.checked ? [] : originalFiles)
}
