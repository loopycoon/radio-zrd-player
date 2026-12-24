#!/bin/sh
# Install a reviewed copy in .git/hooks/pre-push. Never execute code from a checkout here.
set -eu
while read -r local_ref local_sha remote_ref remote_sha
do
    if [ "$remote_ref" = "refs/heads/main" ]; then
        echo "RADIO ZRD: direct main push blocked. Review the exact develop SHA and use a pull request." >&2
        exit 1
    fi
done
exit 0
