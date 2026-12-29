import { mount, unmount } from 'svelte'
import Standings from './Standings.svelte'
import type { Snapshot } from './types'

export function mountStandings(root: HTMLElement) {
    const payload = root.querySelector<HTMLScriptElement>('[data-rank-data]')
    const target = root.querySelector<HTMLElement>('[data-rank-island]')
    const fallback = root.querySelector<HTMLElement>('[data-rank-ssr]')
    const csrf = root.querySelector<HTMLInputElement>('input[name="csrfmiddlewaretoken"]')
    if (!payload?.textContent || !target || !root.dataset.refresh || !root.dataset.csv) return
    const app = mount(Standings, {
        target,
        props: {
            initial: JSON.parse(payload.textContent) as Snapshot,
            labels: { ...root.dataset },
            refreshUrl: root.dataset.refresh,
            csvUrl: root.dataset.csv,
            showVirtual: root.dataset.showVirtual === '1',
            csrfToken: csrf?.value ?? '',
            onReady() {
                if (fallback) fallback.hidden = true
            },
        },
    })
    return () => { void unmount(app) }
}
