#!/bin/sh
# Certbot deploy hook. Ignore all unrelated and shared certificate lineages.
set -eu
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
[ "${RENEWED_LINEAGE:-}" = /etc/letsencrypt/live/radio-zrd.example.invalid ] || exit 0
[ "${RENEWED_DOMAINS:-}" = radio-zrd.example.invalid ] || exit 0
nginx -t
systemctl reload nginx
