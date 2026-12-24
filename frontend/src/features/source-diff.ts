import { createTwoFilesPatch } from 'diff'

export function showSourceDiff(panel: HTMLElement) {
    const first = panel.querySelector('[data-first-source]')?.textContent ?? ''
    const second = panel.querySelector('[data-second-source]')?.textContent ?? ''
    const output = panel.querySelector<HTMLElement>('[data-unified-diff]')
    const identical = panel.querySelector<HTMLElement>('[data-identical]')
    if (!output || !identical) return

    if (first === second) {
        identical.hidden = false
    } else {
        output.textContent = createTwoFilesPatch('A', 'B', first, second)
        output.hidden = false
    }
    panel.querySelectorAll('details').forEach(source => { source.open = false })
}
