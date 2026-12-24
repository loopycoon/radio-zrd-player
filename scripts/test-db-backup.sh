#!/usr/bin/env bash
# Only for a disposable PostgreSQL container with /tmp on tmpfs.
set -euo pipefail
umask 077
[[ $(id -u) != 0 && $(stat --file-system --format=%T /tmp) == tmpfs ]] || exit 2
cd "$(dirname "$0")"
lab=$(mktemp -d /tmp/zrd-pg.XXXXXXXX)
export PGHOST=$lab PGDATA=$lab/data PGUSER=postgres PGDATABASE=zrd_lab
initdb --username=postgres --encoding=UTF8 --locale=C --auth-local=trust --auth-host=reject \
    --no-instructions >/dev/null
pg_ctl -w -l "$lab/postgres.log" -o "-c listen_addresses='' -k $lab" start
trap 'pg_ctl -m fast -w stop' EXIT
createdb "$PGDATABASE"

# Reuse the initial migration's DDL without running Python in the postgres image.
awk '/^def upgrade\(\):/ {u=1} u && /op.execute\("""/ {ddl=1; next}
     ddl && /"""/ {exit} ddl {print}' /migrations/versions/0001_foundation.py |
    psql -X -q -v ON_ERROR_STOP=1
psql -X -q -v ON_ERROR_STOP=1 <<'SQL'
INSERT INTO cities(canonical_name,region_name,external_ref) VALUES ('Тест','Пример','lab');
INSERT INTO users(telegram_id,city_id,role) SELECT 42,id,'owner' FROM cities;
INSERT INTO config_versions(revision,settings,created_by,change_reason)
  SELECT 1,'{"test":true}',id,'test' FROM users;
INSERT INTO config_head(current_id) SELECT id FROM config_versions;
INSERT INTO audit_log(actor_id,action,target_id,diff,reason,request_id)
  SELECT created_by,'test',id,settings,'test',gen_random_uuid() FROM config_versions;
INSERT INTO sessions(digest,user_id,expires_at) SELECT 'test',id,now() FROM users;
SQL
snapshot() {
    psql -X -qAt -v ON_ERROR_STOP=1 -d "$1" -c \
        'SELECT row_to_json(t) FROM (SELECT to_jsonb(c), to_jsonb(u), to_jsonb(v),
          to_jsonb(h), to_jsonb(a) FROM users u JOIN cities c ON c.id=u.city_id
          JOIN config_versions v ON v.created_by=u.id JOIN config_head h ON h.current_id=v.id
          JOIN audit_log a ON a.target_id=v.id AND a.actor_id=u.id) t' | sha256sum
}
expect_failure() {
    if "$@" >/dev/null 2>&1; then
        echo 'A negative test unexpectedly succeeded' >&2
        exit 1
    fi
}

for name in recipient wrong; do
    openssl req -x509 -newkey rsa:3072 -noenc -subj /CN=ZRD-lab -days 1 \
        -out "$lab/$name.crt" -keyout "$lab/$name.key" 2>/dev/null
done
export ZRD_BACKUP_CERT=$lab/recipient.crt
before=$(snapshot "$PGDATABASE")
archive=$lab/backup.cms
checksum=$(bash db-backup.sh "$archive")
digest=${checksum%% *}
expect_failure bash db-backup.sh "$archive"
export ZRD_RESTORE_KEY=$lab/wrong.key
expect_failure bash db-restore.sh "$archive" "$digest" zrd_restore_lab
export ZRD_RESTORE_KEY=$lab/recipient.key
head -c -1 "$archive" >"$lab/truncated.cms"
expect_failure bash db-restore.sh "$lab/truncated.cms" "$digest" zrd_restore_lab
expect_failure bash db-restore.sh "$archive" "$digest" "$PGDATABASE"
bash db-restore.sh "$archive" "$digest" zrd_restore_lab
expect_failure bash db-restore.sh "$archive" "$digest" zrd_restore_lab
[[ "$before" == "$(snapshot "$PGDATABASE")" && "$before" == "$(snapshot zrd_restore_lab)" ]]
[[ $(psql -XAt -d zrd_restore_lab -c 'SELECT count(*) FROM users') == 1 ]]
[[ $(psql -XAt -d zrd_restore_lab -c 'SELECT count(*) FROM sessions') == 0 ]]
expect_failure psql -X -v ON_ERROR_STOP=1 -d zrd_restore_lab -c "UPDATE users SET role='user'"
expect_failure psql -X -v ON_ERROR_STOP=1 -d zrd_restore_lab -c "UPDATE audit_log SET reason='x'"
expect_failure bash db-backup-cycle.sh "$lab"
cycle=$(bash db-backup-cycle.sh /dev/shm)
(cd /dev/shm && printf '%s\n' "$cycle" | sha256sum --check --status)
echo 'PASS unmounted destination rejected and second tmpfs copy read back'
echo 'PASS encrypted archive, checksum, wrong key, corruption, no overwrite, relations, triggers and session exclusion'
