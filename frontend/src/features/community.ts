interface CommentSwap {
    target: HTMLElement
    xhr: XMLHttpRequest
    elt: HTMLElement
}

function mathIn(root: ParentNode) {
    const regions = Array.from(root.querySelectorAll<HTMLElement>('[data-ink-math]'))
    if (root instanceof HTMLElement && root.hasAttribute('data-ink-math')) regions.unshift(root)
    const eligible = regions.filter(region => !region.dataset.mathReady &&
        /\$\$|\\[[(]|~[^~\n]+~/.test(region.textContent || ''))
    if (eligible.length) {
        void import('./math').then(module => eligible.forEach(module.renderMath)).catch(() => {})
    }
}

function drawRating(canvas: HTMLCanvasElement) {
    const points = Array.from(canvas.closest('[data-rating-history]')?.querySelectorAll<HTMLElement>('[data-rating-date]') || [])
        .map(row => ({ time: Date.parse(row.dataset.ratingDate || ''), rating: Number(row.dataset.rating) }))
        .filter(point => Number.isFinite(point.time) && Number.isFinite(point.rating))
        .sort((a, b) => a.time - b.time)
    if (points.length < 2) return () => {}
    const ctx = canvas.getContext('2d')
    if (!ctx) return () => {}
    canvas.hidden = false
    const draw = () => {
        const box = canvas.getBoundingClientRect()
        if (box.width < 1 || box.height < 1) return
        const factor = window.devicePixelRatio || 1
        canvas.width = Math.round(box.width * factor)
        canvas.height = Math.round(box.height * factor)
        ctx.scale(factor, factor)
        const css = getComputedStyle(canvas)
        const minTime = points[0].time
        const maxTime = points.at(-1)!.time
        const min = Math.min(...points.map(point => point.rating))
        const max = Math.max(...points.map(point => point.rating))
        const low = Math.floor((min - 30) / 50) * 50
        const high = Math.ceil((max + 30) / 50) * 50
        const left = 42
        const width = box.width - left - 16
        const height = box.height - 28
        const x = (time: number, index: number) => left + width *
            (maxTime === minTime ? index / (points.length - 1) : (time - minTime) / (maxTime - minTime))
        const y = (rating: number) => 14 + height * (high - rating) / (high - low)
        ctx.font = '12px sans-serif'
        ctx.textAlign = 'right'
        ctx.textBaseline = 'middle'
        ctx.fillStyle = css.getPropertyValue('--muted').trim()
        ctx.strokeStyle = css.getPropertyValue('--rule').trim()
        for (let tick = 0; tick <= 4; tick++) {
            const label = Math.round(low + (high - low) * tick / 4)
            ctx.fillText(String(label), left - 7, y(label))
            ctx.beginPath()
            ctx.moveTo(left, y(label))
            ctx.lineTo(box.width - 8, y(label))
            ctx.stroke()
        }
        ctx.strokeStyle = ctx.fillStyle = css.getPropertyValue('--accent').trim()
        ctx.lineWidth = 2
        ctx.beginPath()
        points.forEach((point, index) => {
            const position: [number, number] = [x(point.time, index), y(point.rating)]
            if (index === 0) ctx.moveTo(...position)
            else ctx.lineTo(...position)
        })
        ctx.stroke()
        for (const [index, point] of points.entries()) {
            ctx.beginPath()
            ctx.arc(x(point.time, index), y(point.rating), 3, 0, Math.PI * 2)
            ctx.fill()
        }
    }
    const resize = new ResizeObserver(draw)
    resize.observe(canvas)
    const theme = new MutationObserver(draw)
    theme.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
    draw()
    return () => { resize.disconnect(); theme.disconnect() }
}

export function setupCommunity() {
    const target = /^#comment-(\d{1,10})$/.exec(window.location.hash)
    if (target && document.getElementById('comments') && !document.getElementById(target[0].slice(1))) {
        const url = new URL(window.location.href)
        if (!url.searchParams.has('comment')) {
            url.searchParams.delete('page')
            url.searchParams.set('comment', target[1])
            window.location.replace(url)
        }
    }

    const lifetime = new AbortController()
    const listen = { signal: lifetime.signal }
    const toolForm = document.querySelector<HTMLElement>('[data-ink-tool-form]')
    if (toolForm) {
        void import('./tools').then(module => {
            if (!lifetime.signal.aborted) module.setupTools(toolForm, lifetime.signal)
        }).catch(() => {})
    }
    const chart = document.querySelector<HTMLCanvasElement>('[data-rating-chart]')
    const disposeChart = chart && drawRating(chart)

    function enablePreview(root: ParentNode) {
        root.querySelectorAll<HTMLButtonElement>('[data-preview-start]').forEach(button => { button.hidden = false })
    }
    enablePreview(document)
    document.addEventListener('click', async event => {
        const button = (event.target as HTMLElement).closest<HTMLButtonElement>('[data-preview-start]')
        const pane = button?.closest<HTMLElement>('[data-community-preview]')
        const wrapper = pane?.querySelector<HTMLElement>('[data-preview-content]')
        const field = pane?.querySelector<HTMLTextAreaElement>('textarea')
        const status = pane?.querySelector<HTMLElement>('[data-preview-status]')
        const csrf = button?.form?.querySelector<HTMLInputElement>('input[name=csrfmiddlewaretoken]')
        if (!button || !pane?.dataset.previewUrl || !wrapper || !field || !csrf) return
        const url = new URL(pane.dataset.previewUrl, location.href)
        if (url.origin !== location.origin) return
        button.disabled = true
        if (status) status.hidden = true
        try {
            const response = await fetch(url, {
                method: 'POST',
                credentials: 'same-origin',
                signal: lifetime.signal,
                body: new URLSearchParams({ content: field.value, csrfmiddlewaretoken: csrf.value, ink: '1' }),
            })
            if (!response.ok || response.redirected || !pane.isConnected) throw new Error('preview unavailable')
            const rendered = new DOMParser().parseFromString(await response.text(), 'text/html')
            rendered.body.querySelectorAll('script, iframe, object, embed, link, meta, .require-mathjax-support')
                .forEach(element => element.remove())
            for (const element of rendered.body.querySelectorAll('*')) {
                for (const attr of Array.from(element.attributes)) {
                    if (attr.name.toLowerCase().startsWith('on')) element.removeAttribute(attr.name)
                }
            }
            wrapper.replaceChildren(...Array.from(rendered.body.childNodes, node => document.importNode(node, true)))
            wrapper.hidden = false
            delete wrapper.dataset.mathReady
            wrapper.dataset.inkMath = ''
            mathIn(wrapper)
        } catch {
            if (status && !lifetime.signal.aborted) {
                status.textContent = status.dataset.previewFailed || ''
                status.hidden = false
            }
        } finally { button.disabled = false }
    }, listen)
    document.addEventListener('htmx:beforeSwap', raw => {
        const event = raw as CustomEvent<CommentSwap>
        const { target, xhr } = event.detail
        if (target?.id !== 'comments' || xhr.status !== 200) return
        if (!new DOMParser().parseFromString(xhr.responseText, 'text/html').getElementById('comments')) {
            event.preventDefault()
            const destination = new URL(xhr.responseURL, location.href)
            if (destination.origin === location.origin) location.assign(destination.href)
        }
    }, listen)
    document.addEventListener('htmx:afterSwap', raw => {
        const { elt } = (raw as CustomEvent<CommentSwap>).detail
        if (elt?.id !== 'comments') return
        enablePreview(elt)
        mathIn(elt)
        elt.querySelector<HTMLElement>('#comments-title')?.focus({
            preventScroll: !elt.classList.contains('problem-discussion'),
        })
    }, listen)
    return () => {
        lifetime.abort()
        disposeChart?.()
    }
}
