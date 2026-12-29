declare module 'katex/contrib/auto-render' {
    interface Options {
        delimiters: Array<{ left: string; right: string; display: boolean }>
        ignoredTags?: string[]
        ignoredClasses?: string[]
        throwOnError?: boolean
    }

    export default function renderMathInElement(element: HTMLElement, options: Options): void
}
