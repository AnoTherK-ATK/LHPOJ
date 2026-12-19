'use strict';

const printWorkspace = document.querySelector('[data-print-workspace]');
if (printWorkspace) initializePrintWorkspace(printWorkspace);

function initializePrintWorkspace(root) {
    const labels = root.dataset;
    const find = name => root.querySelector(`[data-print-${name}]`);
    const csrf = find('csrf').value;
    const statusLabels = {
        CREATED: labels.statusCreated, PREPARING: labels.statusPreparing, READY_FOR_HANDOFF: labels.statusReady,
        FAILED: labels.statusFailed, CANCELLED: labels.statusCancelled, VERIFIED: labels.statusVerified,
        REVOKED: labels.statusRevoked, HELD: labels.statusHeld, SUPERSEDED: labels.statusSuperseded,
    };
    const errorLabels = {
        PREVIEW_EXPIRED: labels.stalePreview, ARTIFACT_SCOPE_MISMATCH: labels.scopeMismatch,
        ARTIFACT_SCOPE_OVERLAP: labels.scopeOverlap, SIGNING_NOT_VERIFIED: labels.notVerified,
        ARTIFACT_INTEGRITY_FAILED: labels.notVerified,
    };
    const jobPanel = find('job-panel');
    const jobStatus = find('job-status');
    const download = find('download');
    const refresh = find('refresh');
    const handoff = find('handoff');
    const originalJob = find('original-job');
    const openReprint = find('open-reprint');
    const reprintPanel = find('reprint-panel');
    const reprintForm = find('reprint-form');
    const reprintPreviewBtn = find('reprint-preview');
    const reprintStatus = find('reprint-status');
    const reprintReview = find('reprint-review');
    const reprintCreateBtn = find('reprint-create');
    const reprintCancel = find('reprint-cancel');
    let activeJob;
    let poll;
    let jobRequest;
    let resetPreview = () => {};
    let reprintPreview = null;
    let reprintGen = 0;
    let reprintExpires;
    let reprintCreating = false;

    function randomKey() {
        return Array.from(crypto.getRandomValues(new Uint8Array(16)),
                          byte => byte.toString(16).padStart(2, '0')).join('');
    }

    function resetReprint(keepPanel = false) {
        reprintGen += 1;
        clearTimeout(reprintExpires);
        reprintPreview = null;
        reprintReview.hidden = true;
        reprintPreviewBtn.disabled = false;
        reprintCreateBtn.disabled = false;
        status(reprintStatus, '');
        if (!keepPanel) {
            reprintPanel.hidden = true;
            openReprint.setAttribute('aria-expanded', 'false');
            reprintForm.reset();
        }
    }

    function status(node, text, isError = false) {
        node.textContent = text;
        node.classList.toggle('archive-error', isError);
    }

    function element(tag, text, className) {
        const node = document.createElement(tag);
        node.textContent = text;
        if (className) node.className = className;
        return node;
    }

    async function request(url, data, key, signal) {
        const headers = {Accept: 'application/json'};
        const controller = new AbortController();
        const abort = () => controller.abort();
        signal?.addEventListener('abort', abort, {once: true});
        const timeout = setTimeout(abort, 20000);
        const options = {headers, credentials: 'same-origin', cache: 'no-store', signal: controller.signal};
        if (data !== undefined) {
            options.method = 'POST';
            options.body = JSON.stringify(data);
            headers['Content-Type'] = 'application/json';
            headers['X-CSRFToken'] = csrf;
            if (key) headers['Idempotency-Key'] = key;
        }
        try {
            const response = await fetch(url, options);
            const body = await response.json().catch(() => null);
            if (!response.ok || !body) {
                const error = new Error();
                error.status = response.status;
                error.code = body?.code;
                throw error;
            }
            return body;
        } finally {
            clearTimeout(timeout);
            signal?.removeEventListener('abort', abort);
        }
    }

    function endpoint(path, params) {
        const url = new URL(path, window.location.origin);
        url.search = new URLSearchParams(params);
        return url;
    }

    function statusLabel(value) {
        return statusLabels[value] || labels.statusUnavailable;
    }

    function jobUrl(id) {
        return `${labels.jobsUrl}/${encodeURIComponent(id)}`;
    }

    async function loadJob() {
        clearTimeout(poll);
        jobRequest?.abort();
        const controller = jobRequest = new AbortController();
        const id = activeJob;
        refresh.disabled = true;
        try {
            const job = await request(jobUrl(id), undefined, undefined, controller.signal);
            if (jobRequest !== controller) return;
            status(jobStatus, statusLabel(job.status));
            find('job-room').textContent = job.room_code;
            find('job-items').textContent = job.item_count;
            find('job-sha').textContent = job.package_sha256 || '';
            download.href = `${jobUrl(id)}/download`;
            download.hidden = !job.download_available;
            handoff.hidden = !job.download_available;
            if (job.reprint_of_job_id) {
                originalJob.href = `${labels.jobPage}${encodeURIComponent(job.reprint_of_job_id)}/`;
                originalJob.hidden = false;
            } else {
                originalJob.hidden = true;
            }
            openReprint.hidden = !job.reprint_available;
            if (!job.reprint_available) resetReprint();
            else reprintPanel.hidden = openReprint.getAttribute('aria-expanded') !== 'true';
            if (job.status === 'CREATED' || job.status === 'PREPARING') poll = setTimeout(loadJob, 2200);
        } catch (error) {
            if (jobRequest !== controller) return;
            download.hidden = true;
            handoff.hidden = true;
            originalJob.hidden = true;
            openReprint.hidden = true;
            reprintPanel.hidden = true;
            status(jobStatus, labels.loadError, true);
        } finally {
            if (jobRequest === controller) refresh.disabled = false;
        }
    }

    function openJob(id, focus = true) {
        resetPreview();
        resetReprint();
        activeJob = id;
        jobPanel.hidden = false;
        [download, handoff, originalJob, openReprint].forEach(node => { node.hidden = true; });
        ['job-room', 'job-items', 'job-sha'].forEach(name => { find(name).textContent = ''; });
        handoff.reset();
        status(jobStatus, labels.loading);
        refresh.hidden = false;
        const detail = find('job-link');
        detail.href = `${labels.jobPage}${encodeURIComponent(id)}/`;
        detail.hidden = id === labels.initialJob;
        if (focus) find('job-panel').querySelector('h3').focus();
        loadJob();
    }

    refresh.addEventListener('click', loadJob);
    handoff.addEventListener('submit', async event => {
        event.preventDefault();
        const id = activeJob;
        const submit = handoff.querySelector('button[type="submit"]');
        submit.disabled = true;
        try {
            const data = Object.fromEntries(new FormData(handoff));
            await request(`${jobUrl(id)}/acknowledgements`, data);
            if (id !== activeJob) return;
            handoff.reset();
            status(jobStatus, labels.handoffSaved);
        } catch {
            if (id === activeJob) status(jobStatus, labels.handoffError, true);
        } finally {
            submit.disabled = false;
        }
    });

    openReprint.addEventListener('click', () => {
        resetPreview();
        reprintPanel.hidden = false;
        openReprint.setAttribute('aria-expanded', 'true');
        reprintForm.elements.reason.focus();
    });
    reprintCancel.addEventListener('click', () => {
        resetReprint();
        openReprint.focus();
    });
    reprintForm.elements.reason.addEventListener('input', () => {
        if (reprintPreview?.reason === reprintForm.elements.reason.value.trim()) return;
        if (reprintPreview || !reprintReview.hidden || reprintStatus.textContent) resetReprint(true);
    });
    reprintForm.addEventListener('submit', async event => {
        event.preventDefault();
        if (reprintCreating) return;
        const reason = reprintForm.elements.reason.value.trim();
        if (reason.length < 5 || reason.length > 1000) {
            status(reprintStatus, labels.reprintReasonError, true);
            return;
        }
        if (reprintPreview?.attempted && reprintPreview.reason === reason) {
            status(reprintStatus, labels.retryCreate, true);
            reprintCreateBtn.focus();
            return;
        }
        resetReprint(true);
        const jobId = activeJob;
        const gen = reprintGen;
        reprintPreviewBtn.disabled = true;
        status(reprintStatus, labels.reprintLoading);
        try {
            const result = await request(`${jobUrl(jobId)}/reprint-preview`, {reason});
            if (activeJob !== jobId || reprintGen !== gen) return;
            reprintPreview = {token: result.preview_token, reason, key: randomKey(), attempted: false};
            status(reprintStatus, '');
            const summary = result.summary;
            find('reprint-room').textContent = summary.room_code;
            find('reprint-files').textContent = summary.pdf_count;
            find('reprint-copies').textContent = summary.copies_per_item ?? labels.varies;
            find('reprint-pages').textContent = summary.total_pages;
            const warning = find('reprint-warning');
            warning.hidden = !summary.full_bundle_warning;
            warning.textContent = labels.fullBundle;
            find('reprint-items').replaceChildren(...result.items.map(item => {
                const scope = Array.isArray(item.problem_scope) ? item.problem_scope.join(', ') : item.problem_scope;
                const row = element('li', `#${item.ordinal} · ${item.exam_number} · ${scope} · v${item.version} · ${item.copies}× · `);
                row.append(element('code', item.pdf_sha256));
                return row;
            }));
            reprintReview.hidden = false;
            find('reprint-review-heading').focus();
            if (result.expires_in_seconds) {
                reprintExpires = setTimeout(() => {
                    if (reprintPreview && !reprintPreview.attempted && activeJob === jobId && reprintGen === gen) {
                        resetReprint(true);
                        status(reprintStatus, labels.reprintStale, true);
                        reprintPreviewBtn.focus();
                    }
                }, result.expires_in_seconds * 1000);
            }
        } catch (error) {
            if (activeJob === jobId && reprintGen === gen) {
                status(reprintStatus, errorLabels[error.code] || labels.reprintPreviewError, true);
            }
        } finally {
            if (activeJob === jobId && reprintGen === gen) reprintPreviewBtn.disabled = false;
        }
    });
    reprintCreateBtn.addEventListener('click', async () => {
        if (!reprintPreview || reprintCreating) return;
        const current = reprintPreview;
        const jobId = activeJob;
        const gen = reprintGen;
        current.attempted = true;
        reprintCreating = true;
        reprintCreateBtn.disabled = true;
        reprintPreviewBtn.disabled = true;
        reprintCancel.disabled = true;
        reprintForm.elements.reason.readOnly = true;
        status(reprintStatus, '');
        try {
            const job = await request(labels.jobsUrl, {preview_token: current.token, reason: current.reason}, current.key);
            if (activeJob !== jobId || reprintGen !== gen || reprintPreview !== current) return;
            openJob(job.job_id);
        } catch (error) {
            if (activeJob !== jobId || reprintGen !== gen || reprintPreview !== current) return;
            if (!error.status || error.status >= 500 || (error.status === 202 && !error.code)) {
                status(reprintStatus, labels.retryCreate, true);
            } else {
                resetReprint(true);
                status(reprintStatus, errorLabels[error.code] || labels.reprintCreateError, true);
                reprintPreviewBtn.focus();
            }
        } finally {
            reprintCreating = false;
            reprintCancel.disabled = false;
            reprintForm.elements.reason.readOnly = false;
            if (activeJob === jobId && reprintGen === gen) {
                reprintCreateBtn.disabled = false;
                reprintPreviewBtn.disabled = false;
            }
        }
    });

    if (find('history')) {
        const filters = find('history-filters');
        const rows = find('history-rows');
        const more = find('more-jobs');
        const feedback = find('history-status');
        let next;
        let previous;

        async function loadHistory(append = false) {
            previous?.abort();
            const controller = previous = new AbortController();
            const params = {page: append ? next : 1};
            if (filters.elements.room_code.value) params.room_code = filters.elements.room_code.value;
            if (!append) rows.replaceChildren();
            more.hidden = true;
            status(feedback, labels.loading);
            try {
                const page = await request(endpoint(labels.jobsUrl, params), undefined, undefined, controller.signal);
                if (previous !== controller) return;
                page.results.forEach(job => {
                    const row = element('li', '');
                    const open = element('button', labels.showJob);
                    open.type = 'button';
                    const time = new Date(job.created_at).toLocaleString(document.documentElement.lang);
                    row.append(open, document.createTextNode(` ${job.room_code} · ${statusLabel(job.status)} · ${time}`));
                    open.addEventListener('click', () => openJob(job.job_id));
                    rows.append(row);
                });
                next = page.next;
                more.hidden = !next;
                status(feedback, rows.children.length ? '' : labels.emptyJobs);
            } catch (error) {
                if (previous === controller) status(feedback, labels.loadError, true);
            }
        }

        filters.addEventListener('submit', event => {
            event.preventDefault();
            loadHistory();
        });
        more.addEventListener('click', () => loadHistory(true));
        loadHistory();
    }

    if (find('wizard')) initializeWizard();
    if (labels.initialJob) openJob(labels.initialJob, false);

    function initializeWizard() {
        const filters = find('filters');
        const fields = filters.elements;
        const feedback = find('selection-status');
        const seals = find('seals');
        const sealRows = find('seal-rows');
        const more = find('more-seals');
        const previewButton = find('preview');
        const createButton = find('create');
        const previewPanel = find('preview-panel');
        const selected = new Set();
        let artifacts = [];
        let next;
        let sealRequest;
        let preview;
        let revision = 0;
        let expires;
        let search;
        let creating = false;

        function clearPreview() {
            revision += 1;
            clearTimeout(expires);
            preview = null;
            previewPanel.hidden = true;
            previewButton.disabled = selected.size === 0;
        }
        resetPreview = clearPreview;

        function fitsProblem(artifact) {
            return fields.selection_mode.value !== 'SINGLE_PROBLEM' ||
                (artifact.problem_scope.length === 1 && artifact.problem_scope[0] === fields.problem_code.value);
        }

        function updateSelection() {
            clearPreview();
            find('selected-count').textContent = selected.size;
        }

        function visibleArtifacts() {
            const query = fields.candidate.value.trim().toLocaleLowerCase();
            return artifacts.filter(item =>
                (!fields.mode.value || fields.mode.value === item.mode) &&
                `${item.exam_number} ${item.candidate_name}`.toLocaleLowerCase().includes(query));
        }

        function renderSeals() {
            const visible = visibleArtifacts();
            const rows = visible.map(item => {
                const row = document.createElement('tr');
                const heading = element('th', '');
                heading.scope = 'row';
                const label = element('label', '');
                const checkbox = document.createElement('input');
                checkbox.type = 'checkbox';
                checkbox.checked = selected.has(item.artifact_id);
                checkbox.disabled = !item.print_eligible || !fitsProblem(item);
                const identity = element('span', item.exam_number);
                identity.append(element('span', item.candidate_name, 'archive-meta'));
                label.append(checkbox, identity);
                heading.append(label);
                const version = element('td', item.version, '');
                if (item.pdf_sha256) {
                    const sha = element('code', item.pdf_sha256.slice(0, 12), 'archive-meta');
                    sha.title = item.pdf_sha256;
                    version.append(sha);
                }
                const verification = element('td', statusLabel(item.disposition === 'CURRENT' ?
                    item.status : item.disposition));
                if (item.signer_certificate_fingerprint) {
                    const fingerprint = element('code', item.signer_certificate_fingerprint.slice(0, 12), 'archive-meta');
                    fingerprint.title = item.signer_certificate_fingerprint;
                    verification.append(fingerprint);
                }
                row.append(heading, element('td', item.problem_scope.join(', ')), version,
                           element('td', item.page_count ?? ''), verification);
                version.append(element('span', item.mode === 'PER_CANDIDATE' ? labels.perCandidate :
                    labels.perSubmission, 'archive-meta'));
                checkbox.addEventListener('change', () => {
                    if (checkbox.checked) selected.add(item.artifact_id);
                    else selected.delete(item.artifact_id);
                    updateSelection();
                });
                return row;
            });
            sealRows.replaceChildren(...rows);
            seals.hidden = !rows.length;
            find('select-visible').disabled = !visible.some(item => item.print_eligible && fitsProblem(item));
            const mismatch = visible.some(item => item.print_eligible && !fitsProblem(item));
            status(feedback, mismatch ? labels.scopeMismatch : rows.length ? '' : labels.emptySeals);
        }

        async function loadSeals(append = false, clearSelection = false) {
            clearTimeout(search);
            sealRequest?.abort();
            const controller = sealRequest = new AbortController();
            const problem = fields.problem_code;
            const hasProblem = fields.selection_mode.value !== 'ALL_PROBLEMS';
            problem.disabled = !hasProblem;
            find('problem').hidden = !hasProblem;
            find('filter-warning').hidden = fields.selection_mode.value !== 'FILTER_CANDIDATES_WITH_PROBLEM';
            if (!append) {
                artifacts = [];
                if (clearSelection) selected.clear();
                updateSelection();
                sealRows.replaceChildren();
                seals.hidden = true;
            }
            more.hidden = true;
            if (hasProblem && !problem.value) {
                status(feedback, '');
                return;
            }
            const params = {room_code: fields.room_code.value, eligibility: fields.eligibility.value};
            if (fields.candidate.value.trim()) params.candidate = fields.candidate.value.trim();
            if (fields.mode.value) params.mode = fields.mode.value;
            if (hasProblem) params.problem_code = problem.value;
            if (append && next) params.cursor = next;
            status(feedback, labels.loading);
            try {
                const page = await request(endpoint(labels.sealsUrl, params), undefined, undefined, controller.signal);
                if (sealRequest !== controller) return;
                artifacts.push(...page.results);
                next = page.next;
                more.hidden = !next;
                renderSeals();
            } catch (error) {
                if (sealRequest === controller) status(feedback, labels.loadError, true);
            }
        }

        function renderPreview(response) {
            const summary = response.summary;
            find('summary-room').textContent = summary.room_code;
            find('summary-files').textContent = summary.pdf_count;
            find('summary-copies').textContent = summary.copies_per_item;
            find('summary-pages').textContent = summary.total_pages;
            const warning = find('preview-warning');
            warning.hidden = !summary.full_bundle_warning;
            warning.textContent = labels.fullBundle;
            find('summary-items').replaceChildren(...response.items.map(item => {
                const row = element('li', `${item.exam_number} · ${item.problem_scope.join(', ')} · `);
                row.append(element('code', item.pdf_sha256));
                return row;
            }));
            previewPanel.hidden = false;
            previewPanel.querySelector('h3').focus();
        }

        async function previewSelection() {
            if (!selected.size || !filters.reportValidity()) return;
            clearPreview();
            const version = revision;
            previewButton.disabled = true;
            status(feedback, labels.previewLoading);
            const body = {
                room_code: fields.room_code.value, selection_mode: fields.selection_mode.value,
                artifact_ids: [...selected], copies_per_item: Number(fields.copies_per_item.value),
                sort_by: fields.sort_by.value,
            };
            if (!fields.problem_code.disabled) body.problem_code = fields.problem_code.value;
            try {
                const result = await request(labels.previewUrl, body);
                if (version !== revision) return;
                preview = {token: result.preview_token, key: randomKey(), attempted: false};
                status(feedback, '');
                renderPreview(result);
                expires = setTimeout(() => {
                    if (preview && !preview.attempted) {
                        clearPreview();
                        status(feedback, labels.stalePreview, true);
                    }
                }, result.expires_in_seconds * 1000);
            } catch (error) {
                if (version === revision) status(feedback, errorLabels[error.code] || labels.previewError, true);
            } finally {
                if (version === revision) previewButton.disabled = !selected.size;
            }
        }

        createButton.addEventListener('click', async () => {
            if (!preview || creating) return;
            const current = preview;
            const openedJob = activeJob;
            current.attempted = true;
            creating = true;
            createButton.disabled = true;
            status(feedback, '');
            try {
                const job = await request(labels.jobsUrl, {preview_token: current.token}, current.key);
                if (preview !== current || activeJob !== openedJob) return;
                selected.clear();
                updateSelection();
                renderSeals();
                openJob(job.job_id);
            } catch (error) {
                if (preview !== current) return;
                if (!error.status || error.status >= 500 || (error.status === 202 && !error.code)) {
                    status(feedback, labels.retryCreate, true);
                } else {
                    clearPreview();
                    status(feedback, errorLabels[error.code] || labels.createError, true);
                }
            } finally {
                creating = false;
                createButton.disabled = false;
            }
        });

        filters.addEventListener('input', event => {
            clearPreview();
            if (event.target === fields.candidate) {
                clearTimeout(search);
                search = setTimeout(loadSeals, 240);
            }
        });
        filters.addEventListener('change', event => {
            if (['room_code', 'selection_mode', 'problem_code', 'eligibility'].includes(event.target.name)) {
                loadSeals(false, true);
            }
            if (event.target === fields.mode) loadSeals();
        });
        filters.addEventListener('submit', event => {
            event.preventDefault();
            loadSeals();
        });
        more.addEventListener('click', () => loadSeals(true));
        find('select-visible').addEventListener('click', () => {
            visibleArtifacts().filter(item => item.print_eligible && fitsProblem(item))
                .forEach(item => selected.add(item.artifact_id));
            updateSelection();
            renderSeals();
        });
        find('clear-seals').addEventListener('click', () => {
            selected.clear();
            updateSelection();
            renderSeals();
        });
        previewButton.addEventListener('click', previewSelection);
        loadSeals();
    }
}
