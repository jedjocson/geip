-- One-off: remove the World Bank data from an existing geip database (WTO-only rescope).
--
-- Back up first, then run it, then rebuild dbt:
--   docker compose exec geip-db pg_dump -U postgres -Fc geip > geip-before-wto-only.dump
--   docker compose exec -T geip-db psql -U postgres -v ON_ERROR_STOP=1 geip < migrations/001_drop_worldbank.sql
--   then trigger geip_refresh in Airflow (or run dbt build) to rebuild staging, core and marts.
--
-- CASCADE also drops the dbt staging views that read these tables; dbt build recreates them.
-- Restore with: docker compose exec -T geip-db pg_restore -U postgres --clean -d geip < geip-before-wto-only.dump

BEGIN;

-- Their raw.observations / country_meta / indicator_meta rows go with them (ON DELETE CASCADE).
DELETE FROM raw.files WHERE source <> 'wto';

DROP TABLE IF EXISTS raw.observations, raw.country_meta, raw.indicator_meta CASCADE;

ALTER TABLE raw.files DROP COLUMN IF EXISTS source_updated CASCADE;

-- Seeds and models the WTO-only project no longer builds.
DROP TABLE IF EXISTS staging.indicator_units;  -- reseeded by dbt build with the WTO row only

COMMIT;
