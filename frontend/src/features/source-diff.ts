import { createTwoFilesPatch } from 'diff'

function classifyDiffLine(line: string): string {
    if (line.startsWith('+++') || line.startsWith('---') || line.startsWith('===') || line.startsWith('Index:')) {
        return 'diff-line diff-meta'
    }
    if (line.startsWith('@@')) return 'diff-line diff-hunk'
    if (line.startsWith('+')) return 'diff-line diff-add'
    if (line.startsWith('-')) return 'diff-line diff-del'
    return 'diff-line diff-ctx'
}

export function showSourceDiff(panel: HTMLElement) {
    const first = panel.querySelector('[data-first-source]')?.textContent ?? ''
    const second = panel.querySelector('[data-second-source]')?.textContent ?? ''
    const output = panel.querySelector<HTMLElement>('[data-unified-diff]')
    const identical = panel.querySelector<HTMLElement>('[data-identical]')
    if (!output || !identical) return

    if (first === second) {
        identical.hidden = false
    } else {
        const patch = createTwoFilesPatch('A', 'B', first, second)
        const lines = patch.split('\n')
        const fragment = document.createDocumentFragment()
        for (const line of lines) {
            const span = document.createElement('span')
            span.className = classifyDiffLine(line)
            span.textContent = line || ' '
            fragment.appendChild(span)
        }
        output.replaceChildren(fragment)
        output.classList.add('diff-view')
        output.hidden = false
    }
    panel.querySelectorAll('details').forEach(source => { source.open = false })
}
