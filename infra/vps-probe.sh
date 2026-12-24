#!/bin/sh
# A disposable, non-root test. All database and media fixtures live on tmpfs.
set -eu
umask 077
[ "$(id -un)" = zrd-deploy ]
cd "$(dirname "$0")/.."
base="$HOME/radio-zrd"
[ "$base" = /home/zrd-deploy/radio-zrd ]
[ "$(stat -f -c %T /dev/shm)" = tmpfs ]
lib="$base/runtime/usr/lib/x86_64-linux-gnu"
export LD_LIBRARY_PATH="$lib:$lib/blas:$lib/lapack:$lib/pulseaudio"
export PATH="$base/venv/bin:$base/runtime/usr/lib/postgresql/16/bin:$base/runtime/usr/bin:/usr/bin:/bin"
export PYTHONDONTWRITEBYTECODE=1
lab=$(mktemp -d /dev/shm/zrd-p0.XXXXXXXX)
tools=$(mktemp -d "$base/bin.XXXXXXXX")
cleanup() {
    if [ -f "$lab/db/postmaster.pid" ]; then
        pg_ctl -D "$lab/db" -m fast -w stop >/dev/null || return 1
    fi
    python - "$lab" "$tools" <<'PY'
from pathlib import Path
import re, shutil, sys
for p, root, prefix in zip(sys.argv[1:], (Path("/dev/shm"), Path.home()/"radio-zrd"), ("zrd-p0", "bin"), strict=True):
    path = Path(p)
    assert path.resolve().parent == root and re.fullmatch(prefix+r"\.[A-Za-z0-9]{8}", path.name)
    shutil.rmtree(path)
PY
}
trap cleanup EXIT
trap 'exit 1' INT TERM HUP
export TMPDIR="$lab" PGHOST="$lab" PGUSER=zrd
for program in ffmpeg ffprobe fpcalc; do
    test -x "$base/runtime/usr/bin/$program"
    printf '#!/bin/sh\nexport LD_LIBRARY_PATH="%s"\nexec "%s" "$@"\n' \
        "$LD_LIBRARY_PATH" "$base/runtime/usr/bin/$program" >"$tools/$program"
    chmod 700 "$tools/$program"
done
initdb -D "$lab/db" --username=zrd --encoding=UTF8 --locale=C.UTF-8 \
    --auth-local=trust --auth-host=reject --no-instructions >/dev/null
pg_ctl -D "$lab/db" -l "$lab/postgres.log" -w \
    -o "-c listen_addresses='' -k $lab -c jit=off" start
createdb zrd_lab
export ZRD_TEST_DSN="postgresql+psycopg://zrd@/zrd_lab?host=$lab"
psql -d zrd_lab -Atc "select version(), current_setting('listen_addresses') = '';"
python -m tests.private_smoke
# Substitute only search paths for the extracted Ubuntu binaries in this test process.
ZRD_TEST_TOOLS="$tools" python -c '
import os, pytest, sys
os.defpath = os.environ["ZRD_TEST_TOOLS"] + ":" + os.defpath
sys.exit(pytest.main(sys.argv[1:]))
' -q --tb=short -p no:cacheprovider --ignore=tests/test_broadcast.py --ignore=tests/test_stage.py tests
