#!/bin/sh
# Read-only inventory on an already authenticated host. No writes or automatic approvals.
set -eu
PATH=/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin
export PATH
export LC_ALL=C

printf 'mode=inventory_only\nkernel=%s\narchitecture=%s\n' "$(uname -s)" "$(uname -m)"
printf 'cpus=%s\n' "$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo unknown)"
if [ -r /proc/meminfo ]; then
    awk '/^MemTotal:/ {print "ram_kib=" $2} /^MemAvailable:/ {print "available_ram_kib=" $2}' /proc/meminfo
fi
df -Pk / | awk 'NR==2 {print "root_kib=" $2; print "root_free_kib=" $4}'
for program in nginx certbot docker ffmpeg ffprobe fpcalc liquidsoap icecast2 ufw nft; do
    if command -v "$program" >/dev/null 2>&1; then
        printf 'command_%s=found\n' "$program"
    else
        printf 'command_%s=not_in_path\n' "$program"
    fi
done

if [ -d /run/systemd/system ] && command -v systemctl >/dev/null; then
    for unit in nginx docker certbot.timer snap.certbot.renew.timer ufw nftables; do
        if status=$(systemctl is-active "$unit" 2>/dev/null); then
            printf 'unit_%s=active\n' "$unit"
        else
            printf 'unit_%s=%s\n' "$unit" "${status:-unknown}"
        fi
    done
else
    echo 'units=unknown'
fi

if sockets=$(ss -H -ltn 2>/dev/null); then
    for port in 80 443 18780 18000 5432 6379 8000; do
        # Show no customer IPs or process names. A listener is not proof of Internet access.
        printf '%s\n' "$sockets" | awk -v p="$port" '
            $4 ~ (":" p "$") {
                if ($4 ~ /^127\./ || $4 ~ /^\[::1\]:/) local_only=1
                else other=1
            }
            END {
                print "tcp_" p "=" (other ? "non_loopback" : local_only ? "loopback" : "not_seen")
            }'
    done
else
    echo 'listeners=unknown'
fi

# Check only the main file and common enabled sites. Never dump a shared nginx config.
matches=0
unreadable=0
for config in /etc/nginx/nginx.conf /etc/nginx/sites-enabled/* /etc/nginx/conf.d/*.conf; do
    case "$config" in *'*'*) continue ;; esac
    if [ ! -f "$config" ] || [ ! -r "$config" ]; then
        unreadable=1
    elif grep -Eq '^[[:space:]]*server_name[[:space:]]+[^;]*radio-zrd\.duckdns\.org([;[:space:]]|$)' "$config"; then
        matches=$((matches + 1))
    fi
done
printf 'site_files_matching_domain=%s\nincomplete_site_scan=%s\n' "$matches" "$unreadable"
if [ -r /etc/letsencrypt/live/radio-zrd.example.invalid/fullchain.pem ]; then
    echo 'expected_public_chain=readable'
else
    echo 'expected_public_chain=unknown'
fi
echo 'deployment=requires_review'
