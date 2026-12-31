#!/usr/bin/env bash
# Production operator utility at /home/lhpoj/site/restart.sh.
# The active release is selected by /home/lhpoj/current.
set -Eeuo pipefail
umask 027

APP_DIR="${LHPOJ_APP_DIR:-/home/lhpoj/current/site}"
VENV_DIR="${LHPOJ_VENV_DIR:-/home/lhpoj/current/venv}"
NODE_BIN="${LHPOJ_NODE_BIN:-/home/lhpoj/tools/node24/bin/node}"
PYTHON="$VENV_DIR/bin/python"
BACKUP_SCRIPT="/usr/local/bin/auto_backup_gdrive.sh"
BACKUP_LOG_DIR="/home/lhpoj/deploy-logs"
ACTION="${1:-check}"

usage() {
    cat <<'EOF'
Usage: restart.sh [check|restart|assets|migrate|backup|nginx|help]

check    Check the active release and display managed service status (default).
restart  Start Redis and memcached if needed, then restart the five application services, keeping Beat stopped until
         the bridge, event server, worker and web service are RUNNING.
assets   Explicitly install frontend dependencies, build and collect assets.
migrate  Explicitly display and apply pending database migrations.
backup   Run the existing complete Google Drive backup and retain its log.
nginx    Validate nginx configuration and reload it.

This script does not pull code, select a release, delete environments, clear
logs, or restart unrelated Supervisor programs.
Run backup/migrate and any release switch during the approved deployment flow.
EOF
}

case "$ACTION" in
    help|--help|-h) usage; exit 0 ;;
    check|restart|assets|migrate|backup|nginx) ;;
    *) usage >&2; exit 2 ;;
esac
if (( $# > 1 )); then
    usage >&2
    exit 2
fi

export PATH="$VENV_DIR/bin:$(dirname "$NODE_BIN"):$PATH"
export LHPOJ_INK_ENABLED="${LHPOJ_INK_ENABLED:-1}"
export LHPOJ_INK_HMR=0

failure() {
    printf 'Operation failed during %s at line %s. Inspect service logs before retrying.\n' \
        "$ACTION" "$1" >&2
}
trap 'failure "$LINENO"' ERR

lock_operation() {
    command -v flock >/dev/null
    exec 8>/home/lhpoj/.lhpoj-maintenance.lock
    if ! flock -n 8; then
        printf 'Another LHPOJ maintenance operation is active.\n' >&2
        exit 1
    fi
}

runtime_check() {
    [[ -d "$APP_DIR" && -x "$PYTHON" && -x "$NODE_BIN" ]]
    cd -- "$APP_DIR"
    "$PYTHON" --version
    "$NODE_BIN" -e '
      const [major, minor] = process.versions.node.split(".").map(Number);
      if (!((major === 20 && minor >= 19) || (major === 22 && minor >= 12) || major > 22)) {
        console.error("Node does not satisfy frontend/package.json");
        process.exit(1);
      }
      console.log(`Node ${process.versions.node}`);
    '
}

django_check() {
    "$PYTHON" manage.py check
    "$PYTHON" manage.py check_ink_assets
}

running_services() {
    sudo -n supervisorctl status site bridged celery beat wsevent
}

case "$ACTION" in
    check)
        runtime_check
        django_check
        sudo -v
        running_services
        ;;
    backup)
        lock_operation
        [[ "$(id -un)" == lhpoj && -x "$BACKUP_SCRIPT" ]]
        mkdir -p -- "$BACKUP_LOG_DIR"
        backup_log="$BACKUP_LOG_DIR/backup-$(date -u +%Y%m%dT%H%M%SZ).log"
        printf 'Running the complete backup; output retained in %s\n' "$backup_log"
        "$BACKUP_SCRIPT" 2>&1 | tee "$backup_log"
        printf 'Backup script completed successfully.\n'
        ;;
    assets)
        lock_operation
        runtime_check
        npm ci
        ./make_style.sh
        npm --prefix frontend ci
        npm --prefix frontend run build
        npm --prefix frontend run test:contest
        "$PYTHON" manage.py compilemessages
        "$PYTHON" manage.py compilejsi18n
        "$PYTHON" manage.py check_ink_assets
        "$PYTHON" manage.py collectstatic --noinput
        ;;
    migrate)
        lock_operation
        runtime_check
        "$PYTHON" manage.py migrate --plan
        "$PYTHON" manage.py migrate --noinput
        django_check
        ;;
    nginx)
        lock_operation
        sudo -v
        sudo nginx -t
        sudo systemctl reload nginx
        ;;
    restart)
        lock_operation
        runtime_check
        sudo -v
        sudo systemctl start redis-server memcached
        django_check
        state="$(sudo supervisorctl status beat)" || {
            case "$state" in
                *STOPPED*|*EXITED*|*FATAL*|*BACKOFF*) ;;
                *) printf '%s\n' "$state" >&2; exit 1 ;;
            esac
        }
        if [[ "$state" == *RUNNING* ]]; then
            sudo supervisorctl stop beat
        fi
        sudo supervisorctl restart bridged wsevent celery site
        sudo supervisorctl status bridged wsevent celery site
        sudo supervisorctl start beat
        running_services
        printf 'Managed services are RUNNING. Verify HTTP, grading and background tasks.\n'
        ;;
esac
