const MAX_PATHS = 256;
const MAX_PATH_POINTS = 4096;
const MAX_POINTS = 12000;

export function bindSignaturePointer(canvas, { begin, extend, end, cancel }) {
    let activePointerId = null;

    function getPoint(event) {
        const rect = canvas.getBoundingClientRect();
        const x = Math.round((event.clientX - rect.left) * canvas.width / rect.width);
        const y = Math.round((event.clientY - rect.top) * canvas.height / rect.height);
        return {
            x: Math.min(Math.max(0, x), canvas.width),
            y: Math.min(Math.max(0, y), canvas.height),
        };
    }

    function release() {
        const id = activePointerId;
        activePointerId = null;
        if (canvas.hasPointerCapture(id)) {
            canvas.releasePointerCapture(id);
        }
    }

    function reset() {
        if (activePointerId !== null) {
            release();
            cancel();
        }
    }

    canvas.addEventListener('pointerdown', (event) => {
        if (!event.isPrimary || event.button !== 0 || activePointerId !== null) {
            return;
        }
        try {
            canvas.setPointerCapture(event.pointerId);
        } catch {
            return;
        }
        activePointerId = event.pointerId;
        begin(getPoint(event));
    });
    canvas.addEventListener('pointermove', (event) => {
        if (event.pointerId === activePointerId) {
            extend(getPoint(event));
        }
    });
    canvas.addEventListener('pointerup', (event) => {
        if (event.pointerId === activePointerId) {
            const point = getPoint(event);
            release();
            end(point);
        }
    });
    for (const type of ['pointercancel', 'lostpointercapture']) {
        canvas.addEventListener(type, (event) => {
            if (event.pointerId === activePointerId) {
                reset();
            }
        });
    }
    return reset;
}

function initCandidateReview(review) {
    const { digest, templateVersion, consentVersion, challengeUrl, confirmUrl, previewUrl } = review.dataset;
    const consent = review.querySelector('[data-consent]');
    const start = review.querySelector('[data-start-ink]');
    const status = review.querySelector('[data-review-status]');
    const ink = review.querySelector('[data-ink]');
    const canvas = review.querySelector('[data-pad]');
    const clear = review.querySelector('[data-clear-ink]');
    const undo = review.querySelector('[data-undo-ink]');
    const redo = review.querySelector('[data-redo-ink]');
    const submit = review.querySelector('[data-submit-confirmation]');
    const context = canvas.getContext('2d');
    const paths = [];
    const undone = [];
    let stroke = null;
    let pointCount = 0;
    let pending = null;
    let challenge = null;
    let expiryTimer;
    let attempt = null;
    let confirmed = false;

    function isCurrentPreview() {
        return window.location.pathname + window.location.search === previewUrl;
    }

    function canDraw() {
        return consent.checked && challenge && performance.now() < challenge.expiresAt && isCurrentPreview();
    }

    function updateControls() {
        start.disabled = !consent.checked || pending !== null || challenge !== null;
        consent.disabled = attempt !== null || confirmed;
        const hasCommittedInk = !attempt && stroke === null && paths.length > 0;
        undo.disabled = !hasCommittedInk;
        clear.disabled = !hasCommittedInk;
        redo.disabled = attempt !== null || stroke !== null || undone.length === 0;
        submit.disabled = attempt ? attempt.sending : (stroke !== null || !paths.some((path) => path.length > 1));
    }

    function draw(point, previous) {
        context.beginPath();
        if (previous) {
            context.moveTo(previous.x, previous.y);
            context.lineTo(point.x, point.y);
            context.stroke();
        } else {
            context.arc(point.x, point.y, context.lineWidth / 2, 0, 2 * Math.PI);
            context.fill();
        }
    }

    function redraw() {
        context.clearRect(0, 0, canvas.width, canvas.height);
        for (const path of paths) {
            path.forEach((point, index) => draw(point, path[index - 1]));
        }
    }

    function appendPoint(point) {
        if (!stroke) {
            return;
        }
        const last = stroke[stroke.length - 1];
        if (last?.x === point.x && last?.y === point.y) {
            return;
        }
        if (stroke.length >= MAX_PATH_POINTS || pointCount + stroke.length >= MAX_POINTS) {
            status.textContent = 'Đã đạt giới hạn nét ký. Hãy hoàn tác hoặc xóa để ký lại.';
            return;
        }
        stroke.push(point);
        draw(point, last);
    }

    consent.checked = false;
    if (!context || !window.PointerEvent) {
        status.textContent = 'Trình duyệt này không hỗ trợ ô ký. Hãy báo giám thị để được hỗ trợ.';
        return () => null;
    }
    context.fillStyle = context.strokeStyle = '#172535';
    context.lineWidth = 3;
    context.lineCap = 'round';

    const resetPointer = bindSignaturePointer(canvas, {
        begin(point) {
            if (attempt) {
                return;
            }
            if (!canDraw()) {
                resetReview('Phiên ký đã hết hạn. Hãy kiểm tra lại hồ sơ để mở ô ký mới.');
                return;
            }
            if (paths.length >= MAX_PATHS || pointCount >= MAX_POINTS) {
                status.textContent = 'Đã đạt giới hạn nét ký. Hãy hoàn tác hoặc xóa để ký lại.';
                return;
            }
            stroke = [];
            appendPoint(point);
            updateControls();
        },
        extend: appendPoint,
        end(point) {
            if (stroke) {
                appendPoint(point);
                pointCount += stroke.length;
                paths.push(stroke);
                undone.length = 0;
                stroke = null;
                updateControls();
            }
        },
        cancel() {
            stroke = null;
            redraw();
            updateControls();
        },
    });

    function resetReview(message) {
        pending?.abort();
        pending = null;
        attempt?.controller.abort();
        attempt = null;
        challenge = null;
        window.clearTimeout(expiryTimer);
        resetPointer();
        paths.length = undone.length = pointCount = 0;
        redraw();
        ink.hidden = true;
        start.hidden = confirmed;
        submit.textContent = 'Gửi xác nhận';
        consent.checked = false;
        status.textContent = message;
        updateControls();
    }

    consent.addEventListener('change', () => {
        if (consent.checked) {
            status.textContent = '';
            updateControls();
        } else {
            resetReview('Hãy đánh dấu xác nhận để mở lại ô ký.');
        }
    });

    start.addEventListener('click', async () => {
        if (start.disabled) {
            return;
        }
        if (!isCurrentPreview()) {
            resetReview('Bản xem trước đã thay đổi. Hãy mở lại liên kết hồ sơ.');
            return;
        }
        const controller = new AbortController();
        const requestedAt = performance.now();
        pending = controller;
        status.textContent = 'Đang mở ô ký…';
        updateControls();
        try {
            const response = await fetch(challengeUrl, {
                method: 'POST',
                credentials: 'same-origin',
                signal: controller.signal,
                headers: {
                    'X-CSRFToken': review.querySelector('[data-csrf]').value,
                    'If-Match': `"${digest}"`,
                },
            });
            const data = await response.json();
            if (pending !== controller) {
                return;
            }
            if (!response.ok) {
                if (data.code === 'PDF_PREVIEW_REQUIRED') {
                    status.textContent = 'Hãy mở PDF xem trước của hồ sơ này rồi thử lại.';
                } else if (data.code === 'PDF_PREVIEW_UNAVAILABLE') {
                    status.textContent = 'PDF xem trước hiện không khả dụng. Hãy thử lại hoặc báo giám thị.';
                } else if (response.status === 401 || response.status === 403) {
                    resetReview('Hãy đăng nhập lại và mở bản xem trước mới.');
                } else if (response.status === 409 || response.status === 404) {
                    resetReview('Phiên ký không còn khả dụng cho hồ sơ này. Hãy mở lại liên kết hồ sơ.');
                } else {
                    status.textContent = 'Chưa mở được ô ký. Hãy thử lại hoặc báo giám thị.';
                }
                return;
            }
            const expiresAt = requestedAt + data.expires_in_seconds * 1000;
            if (data.selection_digest !== digest || data.template_version !== templateVersion ||
                data.consent_text_version !== consentVersion || data.preview_url !== previewUrl ||
                !isCurrentPreview() || typeof data.challenge_token !== 'string' || !data.challenge_token ||
                !Number.isSafeInteger(data.expires_in_seconds) || expiresAt <= performance.now()) {
                resetReview('Phiên ký không khớp với bản xem trước hoặc đã hết hạn. Hãy kiểm tra lại hồ sơ.');
                return;
            }
            challenge = { token: data.challenge_token, expiresAt };
            start.hidden = true;
            ink.hidden = false;
            ink.querySelector('h3').focus();
            status.textContent = 'Ô ký đã mở.';
            expiryTimer = window.setTimeout(() => {
                if (attempt) {
                    return;
                }
                const wasInInk = ink.contains(document.activeElement);
                resetReview('Phiên ký đã hết hạn. Hãy kiểm tra lại hồ sơ để mở ô ký mới.');
                if (wasInInk) {
                    consent.focus();
                }
            }, expiresAt - performance.now());
        } catch {
            if (!controller.signal.aborted) {
                status.textContent = 'Chưa mở được ô ký. Hãy kiểm tra kết nối và thử lại.';
            }
        } finally {
            if (pending === controller) {
                pending = null;
                updateControls();
            }
        }
    });

    undo.addEventListener('click', () => {
        const path = paths.pop();
        undone.push(path);
        pointCount -= path.length;
        redraw();
        status.textContent = 'Đã hoàn tác nét cuối.';
        updateControls();
    });
    redo.addEventListener('click', () => {
        const path = undone.pop();
        paths.push(path);
        pointCount += path.length;
        redraw();
        status.textContent = 'Đã khôi phục nét ký.';
        updateControls();
    });
    clear.addEventListener('click', () => {
        paths.length = undone.length = pointCount = 0;
        redraw();
        status.textContent = 'Đã xóa chữ ký.';
        updateControls();
    });
    window.addEventListener('pagehide', () => {
        if (!confirmed) {
            resetReview('');
        }
    });
    window.addEventListener('pageshow', (event) => {
        if (event.persisted && !confirmed) {
            resetReview('');
        }
    });
    updateControls();

    function confirmationPayload() {
        if (!canDraw() || stroke !== null || !paths.some((path) => path.length > 1)) {
            return null;
        }
        return {
            challenge_token: challenge.token,
            selection_digest: digest,
            consent_accepted: true,
            confirmation_method: 'CANDIDATE',
            signature_strokes: {
                width: canvas.width,
                height: canvas.height,
                paths: paths.map((path) => path.map((point) => ({ ...point }))),
            },
        };
    }

    submit.addEventListener('click', async () => {
        if (submit.disabled) {
            return;
        }
        if (!attempt) {
            const payload = confirmationPayload();
            if (!payload) {
                resetReview('Phiên ký đã hết hạn. Hãy kiểm tra lại hồ sơ để mở ô ký mới.');
                return;
            }
            const random = crypto.getRandomValues(new Uint8Array(16));
            const key = Array.from(random, (byte) => byte.toString(16).padStart(2, '0')).join('');
            attempt = { key, body: JSON.stringify(payload), controller: new AbortController() };
        }
        const submission = attempt;
        submission.sending = true;
        submit.textContent = 'Đang gửi…';
        status.textContent = 'Đang gửi xác nhận hồ sơ.';
        updateControls();
        try {
            const response = await fetch(confirmUrl, {
                method: 'POST',
                credentials: 'same-origin',
                signal: submission.controller.signal,
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': review.querySelector('[data-csrf]').value,
                    'Idempotency-Key': submission.key,
                },
                body: submission.body,
            });
            const result = await response.json();
            if (attempt !== submission) {
                return;
            }
            if (response.status === 202 && result.status === 'CONFIRMED_PENDING_PDF' && result.confirmation_id) {
                confirmed = true;
                resetReview(`Đã xác nhận hồ sơ. Đang chờ tạo PDF. Mã biên nhận ${result.confirmation_id}.`);
                status.focus();
            } else if ([401, 403, 404, 409].includes(response.status)) {
                resetReview('Phiên ký không còn khả dụng. Hãy mở lại hồ sơ để kiểm tra trạng thái xác nhận.');
                status.focus();
            } else if (response.status === 422) {
                attempt = null;
                submit.textContent = 'Gửi xác nhận';
                status.textContent = 'Chưa thể xác nhận hồ sơ. Hãy kiểm tra nét ký hoặc báo ban tổ chức.';
                updateControls();
            } else {
                throw new Error('Unconfirmed receipt');
            }
        } catch {
            if (attempt === submission) {
                status.textContent = 'Chưa nhận được biên nhận. Hãy gửi lại để kiểm tra kết quả.';
            }
        } finally {
            if (attempt === submission) {
                submission.sending = false;
                submit.textContent = 'Gửi lại xác nhận';
                updateControls();
            }
        }
    });

    return confirmationPayload;
}

const review = document.querySelector('[data-candidate-review]');
export const readCandidateConfirmation = review ? initCandidateReview(review) : () => null;
