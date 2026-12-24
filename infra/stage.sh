#!/usr/bin/env bash
# Isolated P1 API and opt-in Telegram diagnostics. No production publishing.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
[[ $# == 2 && $2 =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$ ]] || {
    echo 'Usage: stage.sh check|build|database|migrate|start|status|rollback RELEASE' >&2
    echo 'Telegram: stage.sh ids|ids-public|preflight|roundtrip-test-channel RELEASE' >&2
    exit 2
}
export ZRD_RELEASE="$2"
compose() { docker compose --env-file /dev/null -f staging.yaml "$@"; }
case "$1" in
    ids)
        docker run --rm -it --pull never --network none --log-driver none --read-only \
            --cap-drop ALL --security-opt no-new-privileges \
            "zrd-staging:$ZRD_RELEASE" python -m services.bot.ids
        ;;
    ids-public|preflight|roundtrip-test-channel)
        # Root-only host helper forwards allowlisted fields over Docker stdin.
        exec python3 -I secrets.py "$1" --release "$ZRD_RELEASE"
        ;;
    check)
        docker compose version
        compose config --quiet
        ;;
    build) compose build api ;;
    database) compose up -d --wait db ;;
    migrate)
        # Explicit upgrade only. Check the encrypted backup before any subsequent migration.
        compose --profile maintenance run --rm --no-deps migration
        ;;
    start|rollback)
        # Rollback reuses a local image only. Never undo a database migration implicitly.
        docker image inspect "zrd-staging:$ZRD_RELEASE" >/dev/null
        compose up -d --no-build --pull never --no-deps --wait --wait-timeout 90 api
        curl --fail --silent --show-error --max-time 6 http://127.0.0.1:18780/api/v1/health
        ;;
    status) compose ps --format '{{.Service}} {{.State}} {{.Health}}' ;;
    *) exit 2 ;;
esac
