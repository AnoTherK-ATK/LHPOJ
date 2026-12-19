'use strict';

const archiveMatrix = document.querySelector('[data-archive-matrix]');
if (archiveMatrix) initializeMatrix(archiveMatrix);

function initializeMatrix(root) {
    const labels = root.dataset;
    const endpoint = new URL(labels.archiveMatrix, window.location.origin);
    const filtersForm = root.querySelector('.archive-filters');
    const scrollRegion = root.querySelector('.archive-table-wrap');
    const header = scrollRegion.querySelector('thead tr');
    const body = scrollRegion.querySelector('tbody');
    const navigation = root.querySelector('.archive-pagination');
    const previous = navigation.querySelector('[data-previous]');
    const next = navigation.querySelector('[data-next]');
    const matrixStatus = root.querySelector('[data-matrix-status]');
    const matrixRetry = root.querySelector('[data-matrix-retry]');
    const panel = root.querySelector('.archive-panel');
    const panelTitle = panel.querySelector('h4');
    const panelStatus = panel.querySelector('[data-revision-status]');
    const revisionRetry = panel.querySelector('[data-revision-retry]');
    const revisionList = panel.querySelector('[data-revision-list]');
    const form = panel.querySelector('.archive-selection-form');
    const method = form.elements.selection_policy;
    const submission = form.elements.submission_id;
    const reason = form.elements.reason;
    const save = form.querySelector('button[type="submit"]');
    const pendingSaves = new Map();
    const stateLabels = {DRAFT: labels.draft, FROZEN: labels.frozen, CONFIRMED: labels.confirmed};
    let filters = new URLSearchParams();
    let cursors = [''];
    let nextCursor;
    let matrixRequest;
    let revisionsRequest;
    let retryMatrix;
    let active;
    let saving = false;

    function showStatus(node, message = '', isError = false) {
        node.textContent = message;
        node.classList.toggle('archive-error', isError);
    }

    async function request(url, options = {}) {
        const controller = new AbortController();
        const abort = () => controller.abort();
        options.signal?.addEventListener('abort', abort, {once: true});
        const timeout = setTimeout(abort, 15000);
        try {
            const response = await fetch(url, {
                credentials: 'same-origin',
                ...options,
                signal: controller.signal,
                headers: {Accept: 'application/json', ...options.headers},
            });
            const payload = await response.json().catch(() => null);
            if (!response.ok || payload === null) {
                const error = new Error();
                error.code = payload?.code;
                error.status = response.status;
                throw error;
            }
            return payload;
        } finally {
            clearTimeout(timeout);
            options.signal?.removeEventListener('abort', abort);
        }
    }

    function element(tag, text, className) {
        const node = document.createElement(tag);
        node.textContent = text;
        if (className) node.className = className;
        return node;
    }

    function closePanel(restoreFocus = true) {
        revisionsRequest?.abort();
        panel.hidden = true;
        if (restoreFocus && active?.trigger.isConnected) active.trigger.focus();
        active = null;
    }

    function renderRows(data) {
        header.replaceChildren(...[labels.candidate, ...data.problem_codes].map(label => {
            const cell = element('th', label);
            cell.scope = 'col';
            return cell;
        }));
        const rows = data.results.map(row => {
            const tr = document.createElement('tr');
            const head = element('th', row.exam_number);
            head.scope = 'row';
            head.append(element('span', [row.display_name, row.room_code].join(' · '), 'archive-meta'));
            if (row.manage_bundles_url) {
                const link = element('a', labels.manage, 'archive-meta');
                link.href = row.manage_bundles_url;
                link.setAttribute('aria-label', [labels.manage, row.exam_number].join(' · '));
                head.append(link);
            }
            tr.append(head);
            for (const cell of row.cells) {
                const td = document.createElement('td');
                const title = cell.selected_submission_id != null ? '#' + cell.selected_submission_id :
                    cell.eligible ? labels.none : labels.missing;
                const state = stateLabels[cell.selection_state];
                if (cell.eligible) {
                    const button = element('button', title, 'archive-cell');
                    button.type = 'button';
                    button.setAttribute('aria-label', [row.exam_number, cell.problem_code, title, state]
                        .filter(Boolean).join(' · '));
                    button.addEventListener('click', () => openPanel(row, cell, button));
                    td.append(button);
                } else {
                    td.append(element('span', title, 'archive-meta'));
                }
                if (state) td.append(element('span', state, 'archive-meta'));
                tr.append(td);
            }
            return tr;
        });
        body.replaceChildren(...rows);
        scrollRegion.hidden = rows.length === 0;
    }

    async function loadMatrix(newCursors, moveFocus = false) {
        if (saving) return;
        const url = new URL(endpoint);
        url.search = filters;
        const cursor = newCursors[newCursors.length - 1];
        if (cursor) url.searchParams.set('cursor', cursor);
        matrixRequest?.abort();
        const controller = new AbortController();
        matrixRequest = controller;
        previous.disabled = next.disabled = true;
        closePanel(false);
        matrixRetry.hidden = true;
        showStatus(matrixStatus, labels.loading);
        try {
            const data = await request(url, {signal: controller.signal});
            if (controller.signal.aborted) return;
            cursors = newCursors;
            nextCursor = data.next;
            renderRows(data);
            showStatus(matrixStatus, data.results.length ? '' : labels.empty);
            navigation.hidden = cursors.length === 1 && !nextCursor;
            if (moveFocus) (scrollRegion.hidden ? filtersForm.querySelector('button') : scrollRegion).focus();
        } catch {
            if (!controller.signal.aborted) {
                showStatus(matrixStatus, labels.error, true);
                retryMatrix = () => loadMatrix(newCursors, moveFocus);
                matrixRetry.hidden = false;
            }
        } finally {
            if (matrixRequest === controller) {
                previous.disabled = cursors.length < 2;
                next.disabled = !nextCursor;
            }
        }
    }

    function renderRevisions(data) {
        const rows = data.results.map(item => {
            const row = element('li', '#' + item.submission_id + ' · ' + item.language);
            const metadata = [
                labels.received + ' ' + item.received_at,
                item.verdict && labels.verdict + ' ' + item.verdict,
                item.score_snapshot != null && labels.score + ' ' + item.score_snapshot,
                item.score_revision != null && labels.scoreVersion + ' ' + item.score_revision,
                item.source_sha256 && labels.digest + ' ' + item.source_sha256,
                item.submission_id === data.selected_submission_id && labels.selected,
            ].filter(Boolean).join(' · ');
            row.append(element('span', metadata, 'archive-meta'));
            return row;
        });
        revisionList.replaceChildren(...rows);
        const options = data.results.map(item => new Option('#' + item.submission_id + ' · ' + item.language,
            item.submission_id, false, item.submission_id === data.selected_submission_id));
        submission.replaceChildren(...options);
    }

    function syncSaveControls() {
        const pending = pendingSaves.get(active.path);
        if (pending) {
            method.value = pending.payload.selection_policy;
            submission.value = pending.payload.submission_id;
            reason.value = pending.payload.reason;
            showStatus(panelStatus, labels.retrySave, true);
        }
        method.disabled = reason.disabled = saving || Boolean(pending);
        submission.disabled = saving || Boolean(pending) || method.value !== 'MANUAL';
        save.disabled = saving || (!pending && !submission.value);
        save.textContent = pending ? save.dataset.retryLabel : save.dataset.saveLabel;
    }

    async function openPanel(row, cell, trigger, message) {
        if (saving) return;
        revisionsRequest?.abort();
        const path = [endpoint.pathname, encodeURIComponent(row.enrollment_id), 'problems',
            encodeURIComponent(cell.problem_code)].join('/');
        const target = {row, cell, trigger, path};
        active = target;
        const controller = new AbortController();
        revisionsRequest = controller;
        form.hidden = true;
        form.reset();
        revisionList.replaceChildren();
        panelTitle.textContent = [labels.revisions, row.exam_number, cell.problem_code].join(' · ');
        panel.hidden = false;
        panelTitle.focus();
        revisionRetry.hidden = true;
        showStatus(panelStatus, labels.loading);
        try {
            const data = await request(path + '/submissions', {signal: controller.signal});
            if (active !== target || controller.signal.aborted) return;
            target.data = data;
            renderRevisions(data);
            form.hidden = !pendingSaves.has(path) && (!data.can_manage || data.results.length === 0);
            showStatus(panelStatus, message || (data.results.length ? '' : labels.noRevisions), Boolean(message));
            syncSaveControls();
        } catch {
            if (!controller.signal.aborted) {
                showStatus(panelStatus, labels.error, true);
                revisionRetry.hidden = false;
            }
        }
    }

    filtersForm.addEventListener('submit', event => {
        event.preventDefault();
        if (saving) return;
        filters = new URLSearchParams();
        for (const [name, value] of new FormData(filtersForm)) {
            if (value.trim()) filters.set(name, value.trim());
        }
        cursors = [''];
        nextCursor = null;
        scrollRegion.hidden = navigation.hidden = true;
        loadMatrix(cursors, true);
    });
    previous.addEventListener('click', () => loadMatrix(cursors.slice(0, -1), true));
    next.addEventListener('click', () => loadMatrix([...cursors, nextCursor], true));
    matrixRetry.addEventListener('click', () => retryMatrix());
    revisionRetry.addEventListener('click', () => openPanel(active.row, active.cell, active.trigger));
    panel.querySelector('[data-close-panel]').addEventListener('click', () => {
        if (!saving) closePanel();
    });
    panel.addEventListener('keydown', event => {
        if (event.key === 'Escape' && !saving) closePanel();
    });
    method.addEventListener('change', () => {
        if (method.value !== 'MANUAL') {
            submission.value = active.data.recommendations[method.value] ?? '';
        } else if (!submission.value) {
            submission.selectedIndex = 0;
        }
        syncSaveControls();
    });
    form.addEventListener('submit', async event => {
        event.preventDefault();
        if (saving || !active?.data) return;
        const target = active;
        let pending = pendingSaves.get(target.path);
        if (!pending) {
            if (!target.data.can_manage || !submission.value) return;
            // getRandomValues is available on an HTTP-only contest LAN.
            const key = Array.from(crypto.getRandomValues(new Uint8Array(16)),
                byte => byte.toString(16).padStart(2, '0')).join('');
            pending = {
                key,
                etag: target.data.etag,
                payload: {submission_id: Number(submission.value), selection_policy: method.value, reason: reason.value},
            };
        }
        saving = true;
        syncSaveControls();
        showStatus(panelStatus, labels.loading);
        try {
            await request(target.path + '/selection', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': form.elements.csrfmiddlewaretoken.value,
                    'If-Match': pending.etag,
                    'Idempotency-Key': pending.key,
                },
                body: JSON.stringify(pending.payload),
            });
            pendingSaves.delete(target.path);
        } catch (error) {
            saving = false;
            if (!error.status || error.status >= 500 || error.status === 200) {
                pendingSaves.set(target.path, pending);
                syncSaveControls();
                save.focus();
            } else {
                pendingSaves.delete(target.path);
                if (['SELECTION_STALE', 'RECOMMENDATION_CHANGED', 'SELECTION_FROZEN'].includes(error.code)) {
                    openPanel(target.row, target.cell, target.trigger, labels.reviewAgain);
                } else {
                    syncSaveControls();
                    showStatus(panelStatus, labels.saveError, true);
                    save.focus();
                }
            }
            return;
        }
        saving = false;
        await loadMatrix(cursors, true);
        if (!matrixStatus.classList.contains('archive-error')) showStatus(matrixStatus, labels.saved);
    });
    loadMatrix(cursors);
}
