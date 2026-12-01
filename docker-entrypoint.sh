#!/bin/sh
set -e
echo "[entrypoint] ensuring database schema ..."
python scripts/init_db.py
exec "$@"
