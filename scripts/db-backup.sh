#!/usr/bin/env bash
# libpq reads PGHOST, PGDATABASE, PGUSER and optionally PGPASSFILE.
set -euo pipefail
umask 077

: "${PGDATABASE:?Select the source database}"
: "${ZRD_BACKUP_CERT:?Set the path to the public recipient certificate}"
[[ $# == 1 && $1 == /*.cms && ! -e $1 && ! -L $1 ]] || {
    echo 'Choose an unused absolute .cms file path' >&2
    exit 2
}
openssl x509 -in "$ZRD_BACKUP_CERT" -noout -checkend 0 >/dev/null
archive=$1
part=$(mktemp -- "$archive.partial.XXXXXXXX")
trap 'rm -f -- "$part"' EXIT

# No plaintext archive on disk, no private decryption key on the server.
pg_dump --no-password --format=custom --exclude-table-data=public.sessions |
    openssl cms -encrypt -binary -outform DER -aes-256-gcm \
        -recip "$ZRD_BACKUP_CERT" -keyopt rsa_padding_mode:oaep \
        -keyopt rsa_oaep_md:sha256 -out "$part"
test -s "$part"
ln -T -- "$part" "$archive"
sha256sum -- "$archive"
