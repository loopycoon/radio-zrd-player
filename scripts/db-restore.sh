#!/usr/bin/env bash
# Restore only into a NEW database on the designated isolated recovery host.
set -euo pipefail
umask 077

: "${ZRD_RESTORE_KEY:?Set the path to the offline private key}"
[[ $# == 3 && $1 == /*.cms && $2 =~ ^[a-f0-9]{64}$ && $3 =~ ^zrd_restore_[a-z0-9_]{1,48}$ ]] || {
    echo 'Expected absolute .cms path, trusted SHA-256 and zrd_restore_<name>' >&2
    exit 2
}
[[ $(stat --file-system --format=%T /dev/shm) == tmpfs ]] || exit 3
work=$(mktemp -d /dev/shm/zrd-restore.XXXXXXXX)
trap 'rm -f -- "$work/backup.cms" "$work/database.dump"; rmdir -- "$work"' EXIT

# Pin a private copy and compare with a digest obtained via a trusted channel.
cp -- "$1" "$work/backup.cms"
digest=$(sha256sum "$work/backup.cms")
[[ ${digest%% *} == "$2" ]] || { echo 'Backup checksum mismatch' >&2; exit 4; }

# Do not pipe unauthenticated output into pg_restore before CMS has verified the tag.
openssl cms -decrypt -binary -inform DER -in "$work/backup.cms" \
    -inkey "$ZRD_RESTORE_KEY" -out "$work/database.dump"
pg_restore --list "$work/database.dump" >/dev/null
createdb --no-password --template=template0 "$3"
pg_restore --no-password --single-transaction --no-owner --no-acl \
    --dbname="$3" "$work/database.dump"
echo 'Restored to a new database. Check schema, records and permissions before use.'
