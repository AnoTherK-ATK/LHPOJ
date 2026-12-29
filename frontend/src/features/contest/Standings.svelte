<script lang="ts">
    import { onMount } from 'svelte'
    import type { Entry, Labels, Problem, Row, Snapshot } from './types'

    let { initial, labels, refreshUrl, csvUrl, showVirtual, csrfToken, onReady }: {
        initial: Snapshot
        labels: Labels
        refreshUrl: string
        csvUrl: string
        showVirtual: boolean
        csrfToken: string
        onReady: () => void
    } = $props()

    let snapshot = $state<Snapshot>(initial)
    let replayFrame = $state<Snapshot>()
    let replay = $state(false)
    let replayComponent = $state<typeof import('./Replay.svelte').default>()
    let fetching = $state(false)
    let problem = $state('')
    let organization = $state('')
    let suppress = $state(false)
    let clock = $state(Date.now())
    let version = 0
    let restoreReplay = false
    let active = true
    const lifetime = new AbortController()
    let controller: AbortController | undefined
    let current = $derived(replayFrame ?? snapshot)
    let rows = $derived(current.own_row ? [current.own_row] : (current.participations ?? []))
    let orgs = $derived(Array.from(new Set(rows.flatMap(row => row.user.organization?.short_name || []))).sort())
    let shownRows = $derived(organization ? rows.filter(row => row.user.organization?.short_name === organization) : rows)
    let canReplay = $derived(!!snapshot.contest.replay_url && !showVirtual && !snapshot.own && !suppress)
    let freezeAt = $derived(snapshot.contest.freeze_at ? Date.parse(snapshot.contest.freeze_at) : Number.NaN)
    let boundary = $derived(!snapshot.contest.can_edit && !snapshot.contest.is_frozen && clock >= freezeAt)
    let csv = $derived(organization ? csvUrl + '&org=' + encodeURIComponent(organization) : csvUrl)
    let canModerate = $derived(current.contest.can_edit && !replay && current.contest.disqualify_url)

    function displayRole(cssClass: string) {
        const ranks = cssClass.split(/\s+/)
        if (ranks.includes('admin')) return 'admin'
        if (ranks.includes('staff') || ranks.includes('contributor')) return 'contributor'
        return ''
    }

    function number(value: number, places = 3) {
        if (!Number.isFinite(value)) return '—'
        return value.toLocaleString(document.documentElement.lang || 'vi', { maximumFractionDigits: places })
    }

    function wholeSeconds(value: number) {
        if (!Number.isFinite(value)) return '—'
        return Math.round(value).toLocaleString(document.documentElement.lang || 'vi', { maximumFractionDigits: 0 })
    }

    let firstSolves = $derived.by(() => {
        const result = new Map<number, { id: number; time: number }>()
        const fmt = current.contest.format
        const config = current.contest.format_config
        if ((fmt === 'ioi' || fmt === 'ioi16') && !config?.cumtime && !config?.last_score_altering) return result
        for (const task of current.problems) {
            for (const row of rows) {
                const entry = row.format_data[task.id]
                if (row.virtual || row.ghost || row.is_disqualified || !entry || entry.pending || entry.is_frozen ||
                    task.points <= 0 || entry.points !== task.points || entry.time === undefined) continue
                const first = result.get(task.id)
                if (!first || entry.time < first.time) result.set(task.id, { id: row.id, time: entry.time })
            }
        }
        return result
    })

    function cellLink(row: Row, task: Problem) {
        const pattern = current.contest.url_templates?.problem_submissions
        if (!pattern || !task.code || row.ghost || replay || current.contest.is_frozen && !current.contest.can_edit) return
        return pattern.replace('__USERNAME__', encodeURIComponent(row.user.username))
            .replace('__PROBLEM__', encodeURIComponent(task.code))
    }

    function cellClass(entry: Entry | undefined, task: Problem) {
        if (!entry) return ''
        if (entry.pending || entry.is_frozen) return 'pending-cell'
        if (entry.points >= task.points && task.points > 0) return 'solved-cell'
        if (entry.points === 0) return 'failed-cell'
        return 'partial-cell'
    }

    async function refresh(force = false) {
        if (!active || (replay && !force) || (fetching && !force)) return
        const generation = ++version
        controller?.abort()
        const request = new AbortController()
        controller = request
        const timeout = window.setTimeout(() => request.abort(), 12000)
        fetching = true
        try {
            const response = await fetch(refreshUrl, {
                credentials: 'same-origin', cache: 'no-store', signal: request.signal,
            })
            if (generation !== version || !active) return
            if (!response.ok || response.redirected || !response.headers.get('content-type')?.includes('application/json')) {
                // A redirect or HTML denial may indicate that the role or access code changed.
                if (response.redirected || [401, 403, 404].includes(response.status) || response.ok) suppress = true
                throw new Error('standings unavailable')
            }
            const data: Snapshot = await response.json()
            if (generation !== version || !active) return
            if (data.contest.key !== initial.contest.key || !Array.isArray(data.problems)) {
                suppress = true
                throw new Error('wrong standings')
            }
            snapshot = data
            suppress = false
            problem = ''
            if (restoreReplay) {
                restoreReplay = false
                replayFrame = undefined
                replay = false
            }
        } catch {
            if (generation === version && active) {
                problem = labels.stale || ''
                if (restoreReplay) {
                    replay = false
                    replayFrame = undefined
                }
            }
        } finally {
            clearTimeout(timeout)
            if (generation === version) fetching = false
        }
    }

    async function openReplay() {
        if (!canReplay || replay) return
        try {
            const component = await import('./Replay.svelte')
            if (!active || !canReplay) return
            ++version
            controller?.abort()
            fetching = false
            problem = ''
            replayComponent = component.default
            replay = true
        } catch { problem = labels.replayRejected || '' }
    }

    function closeReplay() {
        restoreReplay = true
        suppress = true
        replayFrame = undefined
        replay = false
        void refresh(true)
    }

    onMount(() => {
        onReady()
        const refreshClock = () => {
            clock = Date.now()
            if (boundary && !fetching && !problem) void refresh()
        }
        const ticker = window.setInterval(refreshClock, 1000)
        const updater = window.setInterval(() => {
            if (!document.hidden && (!snapshot.contest.ended || snapshot.contest.is_frozen)) void refresh()
        }, 15000)
        const visibility = () => {
            if (!document.hidden) {
                clock = Date.now()
                void refresh()
            }
        }
        document.addEventListener('visibilitychange', visibility, { signal: lifetime.signal })
        return () => {
            active = false
            controller?.abort()
            lifetime.abort()
            clearInterval(ticker)
            clearInterval(updater)
        }
    })
</script>

{#if replay && replayComponent}
    {@const Replay = replayComponent}
    <Replay {snapshot} {labels} onFrame={(frame) => replayFrame = frame} onClose={closeReplay} />
{:else}
    <div class="link-bar standings-controls">
        {#if labels.virtualToggle}
            <a class="button" href={labels.virtualToggle}>{labels.virtualToggleLabel}</a>
        {/if}
        <button type="button" onclick={() => refresh(true)} disabled={fetching}>{labels.refreshLabel}</button>
        {#if !suppress && !boundary}
            <a class="button" href={csv}>{labels.csvLabel}</a>
        {/if}
        {#if canReplay}
            <button class="primary" type="button" onclick={openReplay}>{labels.replay}</button>
        {:else if snapshot.contest.replay_url && (showVirtual || snapshot.own)}
            <span>{labels.replayDisabled}</span>
        {/if}
        {#if orgs.length && !suppress && !boundary}
            <label>{labels.organization}
                <select bind:value={organization}>
                    <option value="">{labels.all}</option>
                    {#each orgs as org}<option value={org}>{org}</option>{/each}
                </select>
            </label>
        {/if}
    </div>
{/if}

{#if problem}<p class="notice" role="alert">{problem}</p>{/if}
{#if current.contest.is_frozen || boundary}
    <p class="notice" role="status">{labels.freeze}
        {#if current.contest.freeze_at}<time datetime={current.contest.freeze_at}>
            {new Date(current.contest.freeze_at).toLocaleString('en-GB', {
                year: 'numeric', month: '2-digit', day: '2-digit',
                hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
            }).replace(',', '')}
        </time>{/if}
    </p>
{/if}
{#if !suppress && !boundary}
    <div class="ranking-scroll standings-scroll" tabindex="0" role="region" aria-label={labels.rank}>
        <table class="ranking-table">
            <thead><tr>
                <th scope="col">{labels.rank}</th><th scope="col">{labels.handle}</th>
                <th scope="col">{labels.points}</th>
                <th scope="col">{labels.time} ({current.contest.format === 'icpc' ? 'min' : 's'})</th>
                <th scope="col">{labels.tieBreak}</th>
                {#each current.problems as task (task.id)}
                    <th scope="col">
                        {#if task.url}<a href={task.url} title={task.name}>{task.label}</a>
                        {:else}{task.label}{/if}
                        <small>{number(task.points)}</small>
                    </th>
                {/each}
                {#if canModerate}<th scope="col" class="standings-moderation"><span class="sr-only">{labels.actions}</span></th>{/if}
            </tr></thead>
            <tbody>
                {#each shownRows as row (row.id)}
                    {const role = $derived(displayRole(row.user.css_class))}
                    <tr data-standings-row={row.user.username}>
                        <td class="number">{row.rank}</td>
                        <th scope="row">
                            {#if row.ghost}
                                <span>{row.user.display_name}</span><small>{labels.ghostLabel}</small>
                            {:else if role}
                                {const roleLabel = $derived(role === 'admin' ? labels.roleAdmin : labels.roleContributor)}
                                <a class="role-handle role-handle--{role}" href={row.user.url} title={roleLabel}>
                                    <span class="role-handle-icon" aria-hidden="true">{role === 'contributor' ? '🔥' : ''}</span>
                                    <span class="role-handle-name">{row.user.display_name}</span><span class="sr-only"> ({roleLabel})</span>
                                </a>
                            {:else}
                                <a class={'handle ' + row.user.css_class} href={row.user.url}>{row.user.display_name}</a>
                            {/if}
                            {#if row.user.organization?.short_name}
                                <small class="ranking-organizations">
                                    <a href={row.user.organization.url}>{row.user.organization.short_name}</a>
                                </small>
                            {/if}
                            {#if row.is_disqualified}<small>{labels.disqualified}</small>{/if}
                            {#if row.virtual > 0}<small>{labels.virtual}</small>{/if}
                        </th>
                        <td class="number">{number(row.score, current.contest.points_precision)}</td>
                        <td class="number">{wholeSeconds(row.cumtime)}</td>
                        <td class="number">{number(row.tiebreaker)}</td>
                        {#each current.problems as task (task.id)}
                            {@const entry = row.format_data[task.id]}
                            {@const link = cellLink(row, task)}
                            {@const first = firstSolves.get(task.id)?.id === row.id}
                            <td class={'number ' + cellClass(entry, task) + (first ? ' first-solve-cell' : '')}>
                                {#if entry}
                                    {#if link}<a href={link}>{number(entry.points)}</a>
                                    {:else}{number(entry.points)}{/if}
                                    {#if entry.pending || entry.is_frozen}
                                        <small>{labels.pending}{entry.pending ? ' (' + entry.pending + ')' : ''}</small>
                                    {/if}
                                    {#if first}<small>{labels.firstSolve}</small>{/if}
                                    {#if entry.time !== undefined}<small>{wholeSeconds(entry.time)} s</small>{/if}
                                    {#if entry.tries !== undefined}<small>{labels.attempts} {entry.tries}</small>{/if}
                                    {#if entry.penalty !== undefined}<small>{labels.penalty} {number(entry.penalty)}</small>{/if}
                                    {#if entry.bonus !== undefined}<small>{labels.bonus} {number(entry.bonus)}</small>{/if}
                                {:else}—{/if}
                            </td>
                        {/each}
                        {#if canModerate}
                            <td class="standings-moderation">
                                {#if !row.ghost}
                                    {const action = $derived(row.is_disqualified ? labels.restore : labels.disqualify)}
                                    <details>
                                        <summary class="button" title={action}><span aria-hidden="true">⋯</span><span class="sr-only">{action} · {row.user.display_name}</span></summary>
                                        <form action={current.contest.disqualify_url} method="post">
                                            <input type="hidden" name="csrfmiddlewaretoken" value={csrfToken}>
                                            <input type="hidden" name="participation" value={row.id}>
                                            <input type="hidden" name="disqualified" value={row.is_disqualified ? '0' : '1'}>
                                            <button type="submit">{action}</button>
                                        </form>
                                    </details>
                                {/if}
                            </td>
                        {/if}
                    </tr>
                {:else}
                    <tr><td colspan={current.problems.length + (canModerate ? 6 : 5)}>{labels.empty}</td></tr>
                {/each}
            </tbody>
        </table>
    </div>
{/if}
