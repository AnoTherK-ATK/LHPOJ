import katex from 'katex'
import 'katex/dist/katex.min.css'

export interface MathSegment {
    type: 'text' | 'math'
    data: string
    raw: string
    display: boolean
}

const IGNORED_TAGS = new Set(['SCRIPT', 'NOSCRIPT', 'STYLE', 'TEXTAREA', 'PRE', 'CODE', 'OPTION', 'MATH'])
const IGNORED_CLASSES = ['katex', 'cm-editor', 'tex-image']

const DELIMITERS: ReadonlyArray<{ left: string; right: string; display: boolean }> = [
    { left: '$$', right: '$$', display: true },
    { left: '\\[', right: '\\]', display: true },
    { left: '\\(', right: '\\)', display: false },
    { left: '~', right: '~', display: false },
]

function isEscaped(text: string, index: number): boolean {
    let backslashes = 0
    for (let i = index - 1; i >= 0 && text[i] === '\\'; i--) backslashes++
    return (backslashes & 1) === 1
}

function findEnd(delimiter: string, text: string, start: number, inlineTilde: boolean): number {
    let i = start
    let braceLevel = 0
    const len = delimiter.length
    while (i < text.length) {
        const ch = text[i]
        if (inlineTilde && ch === '\n') return -1
        if (braceLevel <= 0 && text.slice(i, i + len) === delimiter) {
            if (inlineTilde) {
                if (text[i + 1] === '~' || text[i - 1] === '~') return -1
                if (/\s/.test(text[i - 1] ?? '')) return -1
            }
            return i
        }
        if (ch === '\\') {
            i += 2
            continue
        }
        if (ch === '{') braceLevel++
        else if (ch === '}') braceLevel--
        i++
    }
    return -1
}

export function splitMathSegments(text: string): MathSegment[] {
    const out: MathSegment[] = []
    let cursor = 0
    let textStart = 0

    const flushText = (end: number) => {
        if (end > textStart) {
            out.push({ type: 'text', data: text.slice(textStart, end), raw: text.slice(textStart, end), display: false })
        }
    }

    while (cursor < text.length) {
        let matched: { left: string; right: string; display: boolean } | undefined
        for (const delim of DELIMITERS) {
            if (text.startsWith(delim.left, cursor)) {
                matched = delim
                break
            }
        }
        if (!matched || isEscaped(text, cursor)) {
            cursor++
            continue
        }
        const isTilde = matched.left === '~'
        if (isTilde) {
            // Skip ~~ (strikethrough) and whitespace-prefixed ~ (e.g. "~ 10^5").
            if (text[cursor + 1] === '~' || text[cursor - 1] === '~') {
                cursor += 2
                continue
            }
            const nextChar = text[cursor + 1]
            if (!nextChar || /\s/.test(nextChar)) {
                cursor++
                continue
            }
        }
        const bodyStart = cursor + matched.left.length
        const end = findEnd(matched.right, text, bodyStart, isTilde)
        if (end === -1 || end === bodyStart) {
            cursor++
            continue
        }
        const body = text.slice(bodyStart, end)
        if (isTilde && !body.trim()) {
            cursor++
            continue
        }
        flushText(cursor)
        const raw = text.slice(cursor, end + matched.right.length)
        out.push({ type: 'math', data: body, raw, display: matched.display })
        cursor = end + matched.right.length
        textStart = cursor
    }
    flushText(text.length)
    return out
}

function shouldSkipElement(el: Element): boolean {
    if (IGNORED_TAGS.has(el.tagName)) return true
    for (const cls of IGNORED_CLASSES) {
        if (el.classList.contains(cls)) return true
    }
    return false
}

function renderNode(node: Node) {
    if (node.nodeType === Node.TEXT_NODE) {
        const text = node.textContent ?? ''
        if (!text) return
        const segments = splitMathSegments(text)
        if (segments.length === 1 && segments[0].type === 'text') return
        const frag = document.createDocumentFragment()
        for (const seg of segments) {
            if (seg.type === 'text') {
                frag.appendChild(document.createTextNode(seg.data))
                continue
            }
            const span = document.createElement('span')
            try {
                katex.render(seg.data, span, { displayMode: seg.display, throwOnError: false })
                frag.appendChild(span)
            } catch {
                frag.appendChild(document.createTextNode(seg.raw))
            }
        }
        node.parentNode?.replaceChild(frag, node)
        return
    }
    if (node.nodeType === Node.ELEMENT_NODE) {
        if (shouldSkipElement(node as Element)) return
        // Snapshot childNodes because text replacement mutates the live NodeList.
        for (const child of Array.from(node.childNodes)) renderNode(child)
    }
}

export function renderMath(region: HTMLElement) {
    if (region.dataset.mathReady || !region.isConnected) return
    region.dataset.mathReady = 'true'
    renderNode(region)
}
