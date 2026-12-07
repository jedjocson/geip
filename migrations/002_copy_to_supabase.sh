#!/usr/bin/env bash
# One-off: copy the raw data from the local geip-db container into Supabase, then build dbt there.
#
# Copies raw.files, raw.wto_observations and raw.eurostat_observations as they are, so the revision
# history (every earlier download) moves too; re-fetching would only bring today's values.
# staging, core and marts are not copied: dbt rebuilds them from raw.
#
# Run from the repo root, with the containers up and SUPABASE_DB_* filled in in .env:
#   bash migrations/002_copy_to_supabase.sh
# Refuses to run if Supabase already has raw data, so it can't load anything twice.
set -euo pipefail
cd "$(dirname "$0")/.."

# DBT_* overrides left in the shell (e.g. from an older .env pointing at localhost) would send dbt to
# the wrong database; profiles.yml should read SUPABASE_DB_* only.
unset DBT_HOST DBT_PORT DBT_USER DBT_PASSWORD DBT_DBNAME DBT_SSLMODE
set -a; . ./.env; set +a
: "${SUPABASE_DB_HOST:?set SUPABASE_DB_HOST in .env}"
PY=.venv/bin/python
DBT=.venv/bin/dbt

echo "Creating the raw schema in Supabase (if missing)..."
"$PY" - <<'EOF'
import ingest_wto
with ingest_wto.connect() as conn:
    ingest_wto.ensure_schema(conn)
    n = conn.execute("SELECT count(*) FROM raw.files").fetchone()[0]
    if n:
        raise SystemExit(f"Supabase already has {n} rows in raw.files; not copying again.")
EOF

echo "Copying raw data from geip-db to Supabase..."
# psql runs inside the geip-db container, so nothing needs installing on the Mac.
# transaction_timeout only exists on Postgres 17+; drop it in case Supabase runs an older version.
docker compose exec -T geip-db pg_dump -U postgres --data-only --schema=raw --no-owner geip \
  | grep -v '^SET transaction_timeout' \
  | docker compose exec -T geip-db psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction -q

echo "Checking row counts..."
count() {
  docker compose exec -T geip-db psql "$1" -At -c \
    "SELECT (SELECT count(*) FROM raw.files) || ' files, '
         || (SELECT count(*) FROM raw.wto_observations) || ' WTO rows, '
         || (SELECT count(*) FROM raw.eurostat_observations) || ' Eurostat rows'"
}
local_counts=$(count "dbname=geip user=postgres")
remote_counts=$(count "$DATABASE_URL")
echo "  local:    $local_counts"
echo "  supabase: $remote_counts"
[ "$local_counts" = "$remote_counts" ] || { echo "Row counts differ." >&2; exit 1; }

echo "Building staging, core and marts in Supabase..."
"$DBT" build --project-dir dbt --profiles-dir dbt

echo "Done."
