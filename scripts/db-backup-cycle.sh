#!/usr/bin/env bash
# Only deploy after verifying the remote mount and approving the retention policy.
set -euo pipefail
umask 077
[[ $# == 1 && $1 == /* && $1 != / ]] || exit 2
scripts=$(cd "$(dirname "$0")" && pwd)
cd "$1"
mountpoint --quiet . || { echo 'Backup destination is not mounted' >&2; exit 3; }
work=$(mktemp -d /tmp/zrd-export.XXXXXXXX)
trap 'rm -f -- "$work/backup.cms"; rmdir -- "$work"' EXIT

result=$(bash "$scripts/db-backup.sh" "$work/backup.cms")
digest=${result%% *}
name="zrd-$(date -u +%Y%m%dT%H%M%SZ)-$(openssl rand -hex 8).cms"
dd if="$work/backup.cms" of="$name" bs=1M conv=excl,fsync status=none
actual=$(sha256sum -- "$name")
[[ ${actual%% *} == "$digest" ]] || { echo 'Read-back failed' >&2; exit 4; }
printf '%s\n' "$actual"
