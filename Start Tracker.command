#!/bin/bash
cd "$(dirname "$0")" || exit 1

if lsof -nP -iTCP:8792 -sTCP:LISTEN >/dev/null 2>&1; then
    printf 'Port 8792 is already in use. Stop the existing tracker before starting another.\n'
    exit 1
fi

if [ ! -r config/private/tracker-user-id ]; then
    printf 'Missing config/private/tracker-user-id. Save your Telegram user ID in that file.\n'
    exit 1
fi

export FINANCE_USER_ID
FINANCE_USER_ID=$(<config/private/tracker-user-id)
exec .venv/bin/python tools/tracker/server.py --mfa --open-browser --port 8792
