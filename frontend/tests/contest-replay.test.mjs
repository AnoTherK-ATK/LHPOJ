import assert from 'node:assert/strict'
import test from 'node:test'
import '../../resources/contest-replay-engine.js'

const { compute } = globalThis.LHPOJContestReplay
const problem = { id: 10, points: 300 }
const official = { id: 1, virtual: 0, user: { username: 'student' } }
const history = {
    duration: 3600,
    frozen: 0,
    subs: [[1, 10, 300, 720]],
    participations: [official],
}

function score(format, config, seconds, data = history) {
    return compute(data, {
        contest: { format, format_config: config },
        problems: [problem],
    }, seconds).participations[0]
}

const totals = row => [row.score, row.cumtime, row.tiebreaker, row.rank]

for (const [format, expected] of Object.entries({
    default: [300, 720, 0, 1],
    atcoder: [300, 720, 0, 1],
    ecoo: [319, 0, 0, 1],
    icpc: [300, 12, 12, 1],
    ioi: [300, 0, 0, 1],
    vnoj: [300, 720, 720, 1],
})) {
    test(format + ' matches the server-scored one-submission fixture', () => {
        assert.deepEqual(totals(score(format, {}, 719)), [0, 0, 0, 1])
        assert.deepEqual(totals(score(format, {}, 720)), expected)
    })
}

test('legacy IOI honors both time flags', () => {
    assert.deepEqual(totals(score('ioi', { last_score_altering: true }, 720)), [300, 720, 720, 1])
    assert.deepEqual(totals(score('ioi', { cumtime: true }, 720)), [300, 720, 0, 1])
})

test('a replay freeze includes attempts at the boundary without their awarded points', () => {
    const data = { ...history, frozen: 2880 }
    const frozen = score('icpc', {}, 720, data)
    assert.equal(frozen.score, 0)
    assert.equal(frozen.format_data['10'].is_frozen, true)
    assert.equal(frozen.format_data['10'].tries, 1)
})

test('ECOO counts time but does not award bonuses for a zero score', () => {
    const data = { ...history, subs: [[1, 10, 0, 720]] }
    assert.deepEqual(totals(score('ecoo', { cumtime: true }, 720, data)), [0, 720, 0, 1])
})
