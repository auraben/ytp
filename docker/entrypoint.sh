#!/bin/sh
set -eu

python /app/scripts/ensure_vendor.py
exec python /app/run.py
