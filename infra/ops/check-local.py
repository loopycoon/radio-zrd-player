"""Exercise the staging config with an ephemeral self-signed certificate, never the VPS."""

import argparse
import subprocess
from pathlib import Path

NGINX = "nginx:stable-alpine@sha256:f0727776f9401cbf050049551a438f4a5343b007220b14c9432af54a0bb9a849"
RUN = [
    "docker", "run", "--rm", "--network", "none", "--read-only", "--user", "10001:10001",
    "--tmpfs", "/tmp:size=16m,noexec,nosuid,nodev", "--cap-drop", "ALL",
    "--security-opt", "no-new-privileges", "--log-driver", "none", "--entrypoint", "sh",
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openssl-image", default="zrd-p0:local", choices=["zrd-p0:local", "zrd-deps:local"])
    args = parser.parse_args()
    # Suppress the test key in command lines, logs, shell history and the build context.
    command = """
        set -eu
        cd /tmp
        umask 077
        openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=radio-zrd.example.invalid \
            -addext subjectAltName=DNS:radio-zrd.example.invalid \
            -keyout privkey.pem -out fullchain.pem 2>/dev/null
        tar -cf - fullchain.pem privkey.pem
    """
    cert = subprocess.run([*RUN, args.openssl_image, "-c", command], check=True, stdout=subprocess.PIPE)
    directory = Path(__file__).resolve().parent
    subprocess.run(
        [*RUN, "-v", f"{directory}:/ops:ro", "-i", NGINX, "/ops/test-tls.sh"],
        input=cert.stdout,
        check=True,
    )


if __name__ == "__main__":
    main()
