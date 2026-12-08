#!/usr/bin/env bash
set -euo pipefail

if [[ -f .env ]]; then
  echo ".env already exists; refusing to overwrite."
  exit 0
fi

SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
sed "s|replace-with-32-byte-random-secret|${SECRET}|" .env.example > .env
chmod 600 .env
echo "Created .env with a fresh 256-bit CITTA_LLM_SUPERVISOR_SECRET."
echo "Start Citta with: docker compose up -d"
