#!/usr/bin/env bash
# Encrypt / decrypt the private files with the RESUME_KEY passphrase (same value as the GitHub secret).
#   RESUME_KEY=... tools/seal.sh lock     resume.pdf, private.yaml, data/jobpilot.db  ->  secure/*.gpg
#   RESUME_KEY=... tools/seal.sh unlock   secure/*.gpg  ->  resume.pdf, private.yaml, data/jobpilot.db
set -euo pipefail
cd "$(dirname "$0")/.."
: "${RESUME_KEY:?set RESUME_KEY}"
files=("resume.pdf:secure/resume.pdf.gpg" "private.yaml:secure/private.yaml.gpg" "data/jobpilot.db:secure/jobpilot.db.gpg")
for pair in "${files[@]}"; do
  plain="${pair%%:*}"; enc="${pair##*:}"
  if [ "${1:-}" = lock ]; then
    [ -f "$plain" ] || continue
    mkdir -p secure
    gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-fd 3 3<<<"$RESUME_KEY" \
        --symmetric --cipher-algo AES256 -o "$enc" "$plain"
    echo "locked   $plain -> $enc"
  elif [ "${1:-}" = unlock ]; then
    [ -f "$enc" ] || continue
    mkdir -p "$(dirname "$plain")"
    gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-fd 3 3<<<"$RESUME_KEY" -d -o "$plain" "$enc"
    echo "unlocked $enc -> $plain"
  else
    echo "usage: tools/seal.sh lock|unlock"; exit 1
  fi
done
