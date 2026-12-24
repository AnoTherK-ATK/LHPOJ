<script lang="ts">
    import { onMount } from 'svelte'
    import '../../../../resources/contest-replay-engine.js'
    import type { Labels, ReplayData, Snapshot } from './types'

    let { snapshot, labels, onFrame, onClose }: {
        snapshot: Snapshot
        labels: Labels
        onFrame: (frame: Snapshot | undefined) => void
        onClose: () => void
    } = $props()

    type Engine = { compute: (data: ReplayData, snapshot: Snapshot, elapsed: number) => Snapshot }
    const engine = (globalThis as typeof globalThis & { LHPOJContestReplay: Engine }).LHPOJContestReplay
    let data: ReplayData | undefined = $state()
    let elapsed = $state(0)
    let playing = $state(false)
    let failed = $state(false)
    let ghosts = $state(false)
    let timer = 0

    function frame(time: number, withGhosts: boolean) {
        if (!data) return
        elapsed = Math.max(0, Math.min(data.duration, time))
        // The last official frame comes from the authorized server standings.
        // Ghosts exist only in replay data and use the shared replay scorer.
        const result = elapsed === data.duration && !withGhosts ? snapshot : engine.compute(data, snapshot, elapsed)
        onFrame({
            ...result,
            participations: result.participations?.filter(row => withGhosts || !row.ghost),
        })
        if (elapsed >= data.duration) playing = false
    }

    function toggle() {
        if (!data) return
        if (!playing && elapsed >= data.duration) frame(0, ghosts)
        playing = !playing
    }

    function clock(seconds: number) {
        const units = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, Math.floor(seconds) % 60]
        return units.map(unit => String(unit).padStart(2, '0')).join(':')
    }

    onMount(() => {
        const request = new AbortController()
        let mounted = true
        const timeout = window.setTimeout(() => request.abort(), 15000)
        async function load() {
            try {
                const response = await fetch(snapshot.contest.replay_url!, {
                    credentials: 'same-origin', cache: 'no-store', redirect: 'error', signal: request.signal,
                })
                if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) {
                    throw new Error('replay unavailable')
                }
                const replay: ReplayData = await response.json()
                if (!Number.isFinite(replay.duration) || replay.duration < 1 ||
                    !Array.isArray(replay.subs) || !Array.isArray(replay.participations)) throw new Error('invalid replay')
                if (!mounted) return
                data = replay
                frame(0, false)
                timer = window.setInterval(() => {
                    if (playing) frame(elapsed + 15, ghosts)
                }, 250)
            } catch {
                if (mounted) {
                    failed = true
                    onFrame(undefined)
                }
            } finally { clearTimeout(timeout) }
        }
        void load()
        return () => {
            mounted = false
            clearTimeout(timeout)
            request.abort()
            clearInterval(timer)
        }
    })
</script>

<div class="link-bar replay-controls">
    <button type="button" onclick={onClose}>{labels.back}</button>
    {#if failed}
        <span role="alert">{labels.replayRejected}</span>
    {:else if !data}
        <span role="status">{labels.load}</span>
    {:else}
        <button type="button" onclick={toggle}>{playing ? labels.pause : labels.play}</button>
        <label for="replay-time">{labels.seconds}</label>
        <input type="range" id="replay-time" min="0" max={data.duration} value={elapsed}
               aria-valuetext={clock(elapsed)}
               oninput={(event) => { playing = false; frame(event.currentTarget.valueAsNumber, ghosts) }}>
        <output for="replay-time" class="code-label">{clock(elapsed)} / {clock(data.duration)}</output>
        {#if snapshot.contest.has_ghosts}
            <label class="check">
                <input type="checkbox" checked={ghosts} onchange={(event) => {
                    ghosts = event.currentTarget.checked
                    frame(elapsed, ghosts)
                }}>
                {labels.ghost}
            </label>
        {/if}
    {/if}
</div>
