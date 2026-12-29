export function setupSamples(signal: AbortSignal) {
    for (const sample of document.querySelectorAll<HTMLElement>('.sample-cases')) {
        const cases = Array.from(sample.querySelectorAll<HTMLElement>('.sample-case'))
        const numberOf = (element: HTMLElement) => element.className.match(/\bsample-case-(\d+)\b/)?.[1]
        let pinned: string | undefined
        let hovered: string | undefined
        let focused: string | undefined
        const render = () => {
            const active = hovered ?? focused ?? pinned
            for (const part of cases) part.classList.toggle('is-active', numberOf(part) === active)
        }
        for (const part of cases) {
            const number = numberOf(part)
            if (!number) continue
            part.tabIndex = 0
            part.dataset.caseNumber = number
            part.setAttribute('aria-label', `Test case ${number}`)
            part.addEventListener('pointerenter', event => {
                if (event.pointerType !== 'touch') { hovered = number; render() }
            }, { signal })
            part.addEventListener('pointerleave', () => { hovered = undefined; render() }, { signal })
            part.addEventListener('focus', () => { focused = number; render() }, { signal })
            part.addEventListener('blur', () => { focused = undefined; render() }, { signal })
            part.addEventListener('click', () => { pinned = pinned === number ? undefined : number; render() }, { signal })
            part.addEventListener('keydown', event => {
                if (event.key === 'Escape') {
                    pinned = hovered = focused = undefined
                    part.blur(); render()
                }
                if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault()
                    pinned = pinned === number ? undefined : number; render()
                }
            }, { signal })
        }
    }
}
