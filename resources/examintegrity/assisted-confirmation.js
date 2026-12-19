import { bindSignaturePointer } from './candidate-review.js';

const MAX_PATHS = 256;
const MAX_POINTS_PER_PATH = 4096;
const MAX_TOTAL_POINTS = 12000;

function collectAssistedStroke(paths, points, point) {
    if (!Number.isFinite(point.x) || !Number.isFinite(point.y) || points.length >= MAX_POINTS_PER_PATH) {
        return false;
    }
    const lastPoint = points[points.length - 1];
    if (lastPoint?.x === point.x && lastPoint?.y === point.y) {
        return false;
    }
    const totalPoints = paths.reduce((sum, path) => sum + path.length, points.length);
    if (totalPoints >= MAX_TOTAL_POINTS) {
        return false;
    }
    points.push(point);
    return true;
}

const form = document.querySelector('[data-assistance-form]');
if (form) {
    const method = form.querySelector('[data-method]');
    const ink = form.querySelector('[data-assistance-ink]');
    const canvas = form.querySelector('[data-assistance-pad]');
    const field = form.querySelector('[data-strokes]');
    const status = form.querySelector('[data-assistance-status]');
    const context = canvas.getContext('2d');
    if (context && window.PointerEvent) {
        const device = method.dataset.deviceMethod;
        const paths = [];
        let points = [];

        context.fillStyle = context.strokeStyle = '#172535';
        context.lineWidth = 3;
        context.lineCap = 'round';

        function paint(point, previous) {
            context.beginPath();
            if (previous) {
                context.moveTo(previous.x, previous.y);
                context.lineTo(point.x, point.y);
                context.stroke();
            } else {
                context.arc(point.x, point.y, 1.5, 0, Math.PI * 2);
                context.fill();
            }
        }

        function draw(point) {
            const previous = points[points.length - 1];
            if (collectAssistedStroke(paths, points, point)) {
                paint(point, previous);
            }
        }

        const resetPointer = bindSignaturePointer(canvas, {
            begin(point) {
                if (paths.length < MAX_PATHS) {
                    draw(point);
                }
            },
            extend(point) {
                if (points.length) {
                    draw(point);
                }
            },
            end(point) {
                if (points.length) {
                    draw(point);
                    paths.push(points);
                    points = [];
                }
            },
            cancel() {
                points = [];
                context.clearRect(0, 0, canvas.width, canvas.height);
                for (const path of paths) {
                    path.forEach((point, index) => paint(point, path[index - 1]));
                }
            },
        });

        function clear() {
            resetPointer();
            paths.length = 0;
            points = [];
            context.clearRect(0, 0, canvas.width, canvas.height);
            field.value = '';
        }

        method.querySelector(`option[value="${device}"]`).disabled = false;
        method.addEventListener('change', () => {
            clear();
            ink.hidden = method.value !== device;
            status.textContent = '';
        });
        ink.hidden = method.value !== device;
        form.querySelector('[data-clear-assistance]').addEventListener('click', clear);
        window.addEventListener('pagehide', clear);
        form.addEventListener('submit', (event) => {
            if (method.value !== device) {
                field.value = '';
                return;
            }
            if (points.length || !paths.some((path) => path.length > 1)) {
                status.textContent = 'Hãy mời thí sinh hoàn tất nét ký trước khi ghi biên bản.';
                event.preventDefault();
                return;
            }
            field.value = JSON.stringify({ width: canvas.width, height: canvas.height, paths });
        });
    }
}
