import renderMathInElement from 'katex/contrib/auto-render'
import 'katex/dist/katex.min.css'

export function renderMath(region: HTMLElement) {
    if (region.dataset.mathReady || !region.isConnected) return
    region.dataset.mathReady = 'true'
    renderMathInElement(region, {
        delimiters: [
            { left: '$$', right: '$$', display: true },
            { left: '\\[', right: '\\]', display: true },
            { left: '\\(', right: '\\)', display: false },
            { left: '~', right: '~', display: false },
        ],
        ignoredTags: ['script', 'noscript', 'style', 'textarea', 'pre', 'code', 'option', 'math'],
        ignoredClasses: ['katex', 'cm-editor', 'tex-image'],
        throwOnError: false,
    })
}
