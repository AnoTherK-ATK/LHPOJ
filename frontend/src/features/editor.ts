import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands'
import { bracketMatching, HighlightStyle, StreamLanguage, syntaxHighlighting } from '@codemirror/language'
import { Compartment, EditorState, type Extension } from '@codemirror/state'
import { drawSelection, EditorView, keymap, lineNumbers } from '@codemirror/view'
import { tags } from '@lezer/highlight'

interface EditorOptions {
    chooseFile: () => void
    saveTemplate: () => void
}

const codeHighlightStyle = HighlightStyle.define([
    { tag: tags.comment, class: 'syntax-comment' },
    { tag: tags.keyword, class: 'syntax-keyword' },
    { tag: [tags.typeName, tags.className, tags.namespace, tags.standard(tags.name)], class: 'syntax-type' },
    { tag: [tags.function(tags.variableName), tags.function(tags.propertyName)], class: 'syntax-function' },
    { tag: [tags.string, tags.regexp], class: 'syntax-string' },
    { tag: [tags.number, tags.bool, tags.atom, tags.null, tags.escape, tags.constant(tags.name)], class: 'syntax-value' },
    { tag: [tags.operator, tags.punctuation], class: 'syntax-symbol' },
    { tag: [tags.meta, tags.annotation, tags.macroName], class: 'syntax-directive' },
    { tag: tags.invalid, class: 'syntax-error' },
])

async function languageSupport(mode: string): Promise<Extension> {
    switch (mode) {
        case 'c_cpp': return (await import('@codemirror/lang-cpp')).cpp()
        case 'python': return (await import('@codemirror/lang-python')).python()
        case 'java': return (await import('@codemirror/lang-java')).java()
        case 'javascript': return (await import('@codemirror/lang-javascript')).javascript()
        case 'typescript': return (await import('@codemirror/lang-javascript')).javascript({ typescript: true })
        case 'pascal': return StreamLanguage.define((await import('@codemirror/legacy-modes/mode/pascal')).pascal)
        case 'golang': return StreamLanguage.define((await import('@codemirror/legacy-modes/mode/go')).go)
        case 'rust': return StreamLanguage.define((await import('@codemirror/legacy-modes/mode/rust')).rust)
        case 'csharp': return StreamLanguage.define((await import('@codemirror/legacy-modes/mode/clike')).csharp)
        case 'kotlin': return StreamLanguage.define((await import('@codemirror/legacy-modes/mode/clike')).kotlin)
        default: return []
    }
}

export function mountEditor(textarea: HTMLTextAreaElement, options: EditorOptions) {
    const parent = document.createElement('div')
    parent.className = 'code-editor'
    textarea.after(parent)
    const language = new Compartment()
    const writable = new Compartment()
    const view = new EditorView({
        parent,
        doc: textarea.value,
        extensions: [
            lineNumbers(),
            history(),
            drawSelection(),
            syntaxHighlighting(codeHighlightStyle),
            bracketMatching(),
            language.of([]),
            writable.of([]),
            EditorView.contentAttributes.of({
                'aria-label': textarea.labels?.[0]?.textContent?.trim() || textarea.name,
                'spellcheck': 'false',
                ...(textarea.getAttribute('aria-describedby')
                    ? { 'aria-describedby': textarea.getAttribute('aria-describedby')! } : {}),
            }),
            keymap.of([
                { key: 'Mod-s', run: () => { options.saveTemplate(); return true } },
                { key: 'Mod-o', run: () => { options.chooseFile(); return true } },
                indentWithTab,
                ...defaultKeymap,
                ...historyKeymap,
            ]),
            EditorView.lineWrapping,
            EditorView.updateListener.of(update => {
                if (update.docChanged) {
                    textarea.value = update.state.doc.toString()
                    textarea.dispatchEvent(new Event('input', { bubbles: true }))
                }
            }),
        ],
    })
    const label = textarea.labels?.[0]
    const focusEditor = (event: MouseEvent) => {
        if (!parent.hidden) {
            event.preventDefault()
            view.focus()
        }
    }
    label?.addEventListener('click', focusEditor)
    const keyboardHelp = document.getElementById(textarea.getAttribute('aria-describedby') ?? '')
    if (keyboardHelp) keyboardHelp.hidden = false
    textarea.hidden = true
    let languageRequest = 0
    return {
        focus() { view.focus() },
        setVisible(visible: boolean) { parent.hidden = !visible },
        setReadOnly(readOnly: boolean) {
            view.dispatch({ effects: writable.reconfigure(EditorState.readOnly.of(readOnly)) })
        },
        setText(value: string) {
            view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: value } })
        },
        async setLanguage(mode: string) {
            const request = ++languageRequest
            let extension: Extension = []
            try { extension = await languageSupport(mode) } catch { /* Plain text remains available. */ }
            if (request === languageRequest && parent.isConnected) {
                view.dispatch({ effects: language.reconfigure(extension) })
            }
        },
        destroy() {
            languageRequest += 1
            label?.removeEventListener('click', focusEditor)
            view.destroy()
            parent.remove()
            textarea.hidden = false
            if (keyboardHelp) keyboardHelp.hidden = true
        },
    }
}
