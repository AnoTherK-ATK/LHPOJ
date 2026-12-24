/* Contest replay engine.
 * Scoring functions for all contest formats + virtual ranking computation.
 * Depends on window.renderRankingTable defined in contest-ranking.js.
 *
 * Entry point: window.initContestRanking(rankingData)
 */

(function ($) {
    'use strict';

    var computeVirtualRanking = window.LHPOJContestReplay.compute;

    // ─── Fetch helpers ────────────────────────────────────────────────────────

    function fetchReplayData(url, callback) {
        $.ajax({ url: url, dataType: 'json', cache: false })
            .done(callback)
            .fail(function () { callback(null); });
    }

    function fmtHMS(s) {
        s = Math.floor(Math.max(0, s));
        var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
        return (h ? h + ':' : '') + (h && m < 10 ? '0' : '') + m + ':' + (sec < 10 ? '0' : '') + sec;
    }

    // Grey out and disable a control that can't be used while virtual is showing.
    // Children (not $el itself) are greyed and get pointer-events:none, so mouse
    // events fall through to $el and fire the delegated .replay-blocked tooltip.
    function blockForVirtual($el, tooltip) {
        $el.addClass('replay-blocked').attr('data-tooltip', tooltip);
        $el.children().css({ 'opacity': 0.5, 'pointer-events': 'none' });
        $el.find('input, button').prop('disabled', true);
    }

    // ─── Public entry point ───────────────────────────────────────────────────

    window.initContestRanking = function (rankingData) {
        window.renderRankingTable(rankingData);

        var replayUrl = rankingData.contest && rankingData.contest.replay_url;
        if (!replayUrl) return;

        // Virtual participations have no replay subs, so virtual and ghost/replay
        // are mutually exclusive in the UI.
        var showVirtual = window.CONTEST_SHOW_VIRTUAL;
        var virtualTooltip = window.CONTEST_REPLAY_VIRTUAL_TOOLTIP;

        if (showVirtual) {
            // Floating tooltip that follows the cursor over greyed (replay-blocked) controls.
            var $tip = null;
            $(document)
                .on('mouseenter', '.replay-blocked', function () {
                    if (!$tip) $tip = $('<div class="replay-tooltip"></div>').appendTo('body');
                    $tip.text($(this).attr('data-tooltip')).show();
                })
                .on('mousemove', '.replay-blocked', function (e) {
                    if ($tip) $tip.css({ left: (e.clientX + 12) + 'px', top: (e.clientY + 12) + 'px' });
                })
                .on('mouseleave', '.replay-blocked', function () {
                    if ($tip) $tip.hide();
                });
        }

        // Ghost toggle: swap between the backend ranking and end-of-contest
        // standings (A's live participants + ghosts) computed from the replay file.
        var $ghost = $('#show-ghosts-checkbox');
        if ($ghost.length && showVirtual) {
            // Virtual can't be replayed: grey out the ghost toggle with an explanatory tooltip.
            blockForVirtual($('#show-ghosts-wrap'), virtualTooltip);
        } else if ($ghost.length) {
            $ghost.on('change', function () {
                if (this.checked) {
                    fetchReplayData(replayUrl, function (data) {
                        if (!data) return;
                        window.renderRankingTable(computeVirtualRanking(data, rankingData, data.duration));
                    });
                } else {
                    window.renderRankingTable(rankingData);
                }
            });
            // Show ghosts by default when available (and virtual isn't active).
            $ghost.prop('checked', true).trigger('change');
        }

        var isVirtual      = !!rankingData.own;
        var virtualSubsData = null;
        var timerId        = null;
        var manualElapsed  = null; // null = auto mode
        var $slider = null, $timeLabel = null, $freezeInput = null;

        var supportsFrozen = (rankingData.contest.format === 'icpc' || rankingData.contest.format === 'vnoj');
        var FREEZE_KEY = 'replay_freeze_' + replayUrl;
        var _stored = supportsFrozen ? localStorage.getItem(FREEZE_KEY) : null;
        var frozenOverride = _stored !== null ? parseInt(_stored) : null; // minutes; null = use backend value

        function getLiveElapsed() {
            return (Date.now() / 1000) - rankingData.own.real_start;
        }

        function renderAt(elapsed) {
            var data = frozenOverride !== null
                ? Object.assign({}, virtualSubsData, { frozen: frozenOverride * 60 })
                : virtualSubsData;
            window.renderRankingTable(computeVirtualRanking(data, rankingData, elapsed));
        }

        function updateBar(elapsed, duration) {
            if (!$slider) return;
            $slider.val(Math.floor(elapsed));
            $timeLabel.text(fmtHMS(elapsed) + ' / ' + fmtHMS(duration));
        }

        function createBar(duration) {
            var $bar = $('<div>').css({
                display: 'flex', alignItems: 'center', gap: '8px',
                padding: '6px 0', marginBottom: '8px', fontSize: '13px',
            });
            $slider = $('<input>').attr({ type: 'range', min: 0, max: Math.floor(duration), step: 1 })
                .css({ flex: '1', cursor: 'pointer' });
            $timeLabel = $('<span>').css({ minWidth: '110px', fontFamily: 'monospace' });
            var $endBtn = $('<button>').text(isVirtual ? 'Live' : 'End').css({ fontSize: '12px', padding: '2px 8px' });
            if (supportsFrozen) {
                $freezeInput = $('<input>').attr({ type: 'number', min: 0, placeholder: 'Freeze min' })
                    .css({ width: '90px', fontSize: '12px' });
                if (frozenOverride !== null) $freezeInput.val(frozenOverride);
            }
            $bar.append($('<span>').text('⏱'), $slider, $timeLabel, $endBtn);
            if ($freezeInput) $bar.append($freezeInput);
            $('#ranking-container').before($bar);
            return $endBtn;
        }

        function wireFreezeInput() {
            if (!supportsFrozen) return;
            $freezeInput.on('input', function () {
                var val = this.value.trim();
                if (val === '') {
                    frozenOverride = null;
                    localStorage.removeItem(FREEZE_KEY);
                } else {
                    frozenOverride = Math.max(0, parseInt(val) || 0);
                    localStorage.setItem(FREEZE_KEY, frozenOverride);
                }
                if (!virtualSubsData) {
                    if (!isVirtual && frozenOverride !== null) {
                        $slider.off('mousedown touchstart');
                        fetchReplayData(replayUrl, onReplayLoaded);
                    }
                    return;
                }
                var elapsed = manualElapsed !== null ? manualElapsed
                    : (isVirtual ? Math.min(getLiveElapsed(), virtualSubsData.duration) : virtualSubsData.duration);
                renderAt(elapsed);
            });
        }

        function wireEvents($endBtn) {
            $slider.on('input', function () {
                manualElapsed = parseInt(this.value);
                if (timerId) { clearInterval(timerId); timerId = null; }
                updateBar(manualElapsed, virtualSubsData.duration);
                renderAt(manualElapsed);
            });
            $endBtn.on('click', function () {
                if (isVirtual) {
                    manualElapsed = null;
                    if (!timerId) timerId = setInterval(tick, 30000);
                } else {
                    manualElapsed = Math.floor(virtualSubsData.duration);
                }
                tick();
            });
        }

        function tick() {
            if (!virtualSubsData) return;
            var elapsed = manualElapsed !== null
                ? manualElapsed
                : (isVirtual ? Math.min(getLiveElapsed(), virtualSubsData.duration) : virtualSubsData.duration);
            updateBar(elapsed, virtualSubsData.duration);
            renderAt(elapsed);
            if (isVirtual && manualElapsed === null && elapsed >= virtualSubsData.duration) {
                clearInterval(timerId); timerId = null;
            }
        }

        function onReplayLoaded(data) {
            if (!data) return;
            virtualSubsData = data;
            $slider.attr('max', Math.floor(data.duration));
            wireEvents(_endBtn);
            manualElapsed = parseInt($slider.val());
            updateBar(manualElapsed, data.duration);
            renderAt(manualElapsed);
        }

        var _endBtn;
        if (isVirtual) {
            fetchReplayData(replayUrl, function (data) {
                if (!data) return;
                virtualSubsData = data;
                _endBtn = createBar(data.duration);
                wireFreezeInput();
                wireEvents(_endBtn);
                tick();
                timerId = setInterval(tick, 30000);
            });
        } else {
            _endBtn = createBar(rankingData.contest.replay_duration);
            updateBar(rankingData.contest.replay_duration, rankingData.contest.replay_duration);
            if (showVirtual) {
                // Grey out and disable the replay bar; virtual can't be replayed.
                blockForVirtual($slider.parent(), virtualTooltip);
            } else {
                wireFreezeInput();
                if (frozenOverride !== null) {
                    fetchReplayData(replayUrl, onReplayLoaded);
                } else {
                    $slider.one('mousedown touchstart', function () {
                        fetchReplayData(replayUrl, onReplayLoaded);
                    });
                }
            }
        }
    };

})(jQuery);
