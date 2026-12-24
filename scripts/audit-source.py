"""Scan index blob contents and verify exclusions. No file contents or secrets in output."""

import re
import subprocess
import sys
from pathlib import PurePosixPath

SENSITIVE = """
.env .env.local .env.prod secret.env a/keys.pem a/tls.key a/secrets.json id_rsa
.ssh/authorized_keys .ssh/id_ed25519 a/site.pfx secret.p12 .netrc .npmrc data.dump
backup.tar.gz postgres-data/a pgdata/base data.sql test.db test.sqlite3 users.csv
users.jsonl tmp/a.wav audio.flac x.mp3 clips/test.m4a a.ogg temp.pcm uploads/1
private/notes .tmp/rights/file dist/bundle.js node_modules/app cache/1 secrets/credentials
""".split()
FORBIDDEN = re.compile(
    r"(^|/)(?:\.env(?:$|\.)|id_(?:rsa|ed25519)|authorized_keys|known_hosts|\.ssh/|"
    r"node_modules/|private/|backup[s]?/|cache/|uploads/|\.tmp/|\.venv/|\.aws/)|"
    r"\.(?:db|sqlite.*|dump|sql|key|pem|crt|der|pfx|ppk|p12|cer|zip|tar|gz|rar|7z|"
    r"log|mp3|mp4|flac|wav|ogg|opus|m4a|aac|pcm|avi|webm|mkv|csv|jsonl|bak|env)$", re.I)
SIGNS = [
    re.compile(rb"(?<!\d)\d{5,16}:[\w-]{30,}"),
    re.compile(rb"-----BEGIN [\w ]*PRIVATE KEY-----"),
    re.compile(rb"(?:gh[pousr]_|github_pat_|sk-proj-)[a-zA-Z0-9_]{20,}"),
    re.compile(rb"(?i)https?://[^\s/\"']+:[^\s/@\"']+@"),
    re.compile(rb"(?im)^\s*(?:TELEGRAM_BOT_TOKEN|ACOUSTID_APP_KEY|ACOUSTID_TEST_USER_KEY|"
               rb"GH_TOKEN|GITHUB_TOKEN|AWS_SECRET_ACCESS_KEY)[ \t]*=[ \t]*['\"]?[a-zA-Z0-9_:-]{15,}"),
]


def git(*args):
    return subprocess.check_output(["git", *args])


def main():
    excluded = git("check-ignore", "--no-index", "--", *SENSITIVE).decode().splitlines()
    missing = sorted(set(SENSITIVE) - set(excluded))
    if missing:
        sys.exit("Missing ignore rules: " + ", ".join(missing))
    blocked, count = [], 0
    blobs = {}
    for line in git("ls-files", "-s", "-z").split(b"\0"):
        if not line:
            continue
        meta, name = line.decode().split("\t", 1)
        mode, sha, stage = meta.split()
        count += 1
        if (mode not in ("100644", "100755") or stage != "0" or ".." in PurePosixPath(name).parts
                or (name != ".env.example" and FORBIDDEN.search(name))):
            blocked.append(name)
            continue
        blobs[sha] = name
    batch = subprocess.check_output(["git", "cat-file", "--batch"],
                                    input="".join(sha+"\n" for sha in blobs).encode())
    offset = 0
    for sha, name in blobs.items():
        end = batch.index(b"\n", offset)
        tag, kind, size = batch[offset:end].decode().split()
        if tag != sha or kind != "blob":
            sys.exit("Unexpected Git object")
        data = batch[end+1:end+1+int(size)]
        offset = end+int(size)+2
        if b"\0" in data or len(data) > 2_000_000 or any(p.search(data) for p in SIGNS):
            blocked.append(name)
    if blocked:
        sys.exit("Review required, values withheld: " + ", ".join(blocked))
    print(f"Scanned {count} staged files, verified {len(SENSITIVE)} excluded paths")


if __name__ == "__main__":
    main()
