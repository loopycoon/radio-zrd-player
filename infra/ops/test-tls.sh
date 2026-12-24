#!/bin/sh
# Runs inside the pinned, network-disabled Nginx container. Stdin is a test-only tar.
set -eu
umask 077
cd /tmp
mkdir cert acme
tar -xf - -C cert fullchain.pem privkey.pem
mkdir -p acme/.well-known/acme-challenge
printf challenge > acme/.well-known/acme-challenge/p0
sed -e 's|/etc/letsencrypt/live/radio-zrd.example.invalid|/tmp/cert|g' \
    -e 's|/var/www/radio-zrd-acme|/tmp/acme|g' \
    -e 's|listen 80;|listen 8080;|g' \
    -e 's|listen 443 ssl;|listen 8443 ssl;|g' \
    /ops/radio-zrd.staging.conf > /tmp/site.conf
cat > /tmp/isolated.conf <<'EOF'
worker_processes 1;
pid /tmp/nginx.pid;
error_log stderr warn;
events {}
http {
    access_log off;
    client_body_temp_path /tmp/body;
    proxy_temp_path /tmp/proxy;
    fastcgi_temp_path /tmp/fcgi;
    uwsgi_temp_path /tmp/uwsgi;
    scgi_temp_path /tmp/scgi;
    include /tmp/site.conf;
    server {
        listen 127.0.0.1:18780;
        location = /api/v1/radio/access {
            if ($http_cookie != "test=local") { return 401; }
            return 204;
        }
        location / { return 200 "$http_x_forwarded_proto $host"; }
    }
    server {
        listen 127.0.0.1:18000;
        return 200 "$request_uri,$http_icy_metadata,$http_cookie,$http_authorization";
    }
}
EOF
nginx -t -c /tmp/isolated.conf
nginx -c /tmp/isolated.conf
trap 'command nginx -c /tmp/isolated.conf -s quit' EXIT
domain=radio-zrd.example.invalid
check_http() {
    curl -sS --max-time 5 --resolve "$domain:8080:127.0.0.1" "$@"
}
check_https() {
    curl -sS --max-time 5 --resolve "$domain:8443:127.0.0.1" --cacert cert/fullchain.pem "$@"
}
test "$(check_http "http://$domain:8080/.well-known/acme-challenge/p0")" = challenge
test "$(check_http -o /dev/null -w '%{http_code}' "http://$domain:8080/")" = 308
test "$(check_https "https://$domain:8443/")" = "https $domain"
test "$(check_https --interface 127.0.0.2 -o /dev/null -w '%{http_code}' "https://$domain:8443/")" = 403
for path in /lab/launch /docs /radio/admin/metadata /radio/name.mp3 /admin /openapi.json /.env; do
    test "$(check_https -o /dev/null -w '%{http_code}' "https://$domain:8443$path")" = 404
done
test "$(check_https -o /dev/null -w '%{http_code}' "https://$domain:8443/radio/test")" = 401
test "$(check_https -o /dev/null -w '%{http_code}' "https://$domain:8443/_zrd_radio_check")" = 404
test "$(check_https -X POST -H 'Cookie: test=local' -o /dev/null -w '%{http_code}' "https://$domain:8443/radio/test")" = 403
test "$(check_https -H 'Cookie: test=local' -H 'Authorization: local' -H 'Icy-MetaData: 1' \
    "https://$domain:8443/radio/test?discard=yes")" = "/test.mp3,1,,"
echo 'Local HTTPS, ACME path, headers and access checks passed'

# Validate the hook with shell functions only. No actual certificate or systemctl calls.
nginx() { echo check >> /tmp/hook-check; test "$1" = -t && test "$valid" = yes; }
systemctl() { echo "$*" >> /tmp/hook-check; }
valid=yes
RENEWED_LINEAGE=/etc/letsencrypt/live/radio-zrd.example.invalid
RENEWED_DOMAINS=other.invalid
( . /ops/reload-radio-zrd.sh )
test ! -e /tmp/hook-check
RENEWED_DOMAINS=radio-zrd.example.invalid
( . /ops/reload-radio-zrd.sh )
test "$(cat /tmp/hook-check)" = "$(printf 'check\nreload nginx')"
valid=no
set +e
( . /ops/reload-radio-zrd.sh )
result=$?
set -e
test "$result" != 0
test "$(tail -1 /tmp/hook-check)" = check
echo 'Deploy hook guards passed'
sh /ops/vps-preflight.sh | grep '^deployment=requires_review$'
echo 'Read-only inventory ran inside the container'
