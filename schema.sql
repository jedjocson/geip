-- Global Economic Intelligence Platform: raw storage for WTO Timeseries API and Eurostat ingestion.
-- Safe to run repeatedly. The staging, core and marts schemas are built by dbt (see dbt/).

-- ingest_wto.py and ingest_eurostat.py may both apply this file at once (parallel Airflow tasks);
-- concurrent CREATE ... IF NOT EXISTS can still collide, so take a lock held until commit.
SELECT pg_advisory_xact_lock(hashtext('geip.schema.sql'));

CREATE SCHEMA IF NOT EXISTS raw;

-- One row per distinct download. sha256 (over the parsed rows) makes reruns idempotent.
CREATE TABLE IF NOT EXISTS raw.files (
    file_id         serial PRIMARY KEY,
    source          text        NOT NULL,          -- 'wto' or 'eurostat'
    path            text        NOT NULL,
    sha256          char(64)    NOT NULL UNIQUE,
    ingested_at     timestamptz NOT NULL DEFAULT now(),
    status          text        NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'loaded', 'failed')),
    rows_parsed     integer,
    rows_loaded     integer,
    error           text
);

-- Every row of every WTO Timeseries API download (fetch_wto.py), exactly as in the JSON,
-- including rows without a numeric value. dbt maps the numeric economy codes to ISO3.
CREATE TABLE IF NOT EXISTS raw.wto_observations (
    file_id                         integer NOT NULL REFERENCES raw.files(file_id) ON DELETE CASCADE,
    indicator_category_code         text,
    indicator_category              text,
    indicator_code                  text    NOT NULL,
    indicator                       text,
    reporting_economy_code          text    NOT NULL,
    reporting_economy               text,
    partner_economy_code            text    NOT NULL,
    partner_economy                 text,
    product_classification_code     text,
    product_classification          text,
    product_code                    text    NOT NULL,
    product                         text,
    period_code                     text    NOT NULL,
    period                          text,
    frequency_code                  text,
    frequency                       text,
    unit_code                       text,
    unit                            text,
    year                            integer NOT NULL,
    value_flag_code                 text,
    value_flag                      text,
    text_value                      text,
    value                           double precision,
    PRIMARY KEY (file_id, indicator_code, reporting_economy_code, partner_economy_code,
                 product_code, period_code, year)
);

-- Every row of every Eurostat SDMX-CSV download (fetch_eurostat.py), exactly as in the CSV
-- (empty fields as NULL): dimension codes with their English labels, the value and its flags.
-- dbt maps the geo codes to ISO3.
CREATE TABLE IF NOT EXISTS raw.eurostat_observations (
    file_id             integer NOT NULL REFERENCES raw.files(file_id) ON DELETE CASCADE,
    structure           text,
    structure_id        text    NOT NULL,   -- e.g. ESTAT:TIN00098(1.0)
    structure_name      text,
    freq                text    NOT NULL,
    freq_label          text,
    indic_is            text    NOT NULL,
    indic_is_label      text,
    unit                text    NOT NULL,
    unit_label          text,
    ind_type            text    NOT NULL,
    ind_type_label      text,
    geo                 text    NOT NULL,   -- Eurostat code: EL is Greece, UK the United Kingdom
    geo_label           text,
    time_period         text    NOT NULL,   -- SDMX period, '2024' for annual data
    time_period_label   text,
    obs_value           double precision,
    obs_value_label     text,
    obs_flag            text,               -- e.g. b = break in time series
    obs_flag_label      text,
    conf_status         text,
    conf_status_label   text,
    PRIMARY KEY (file_id, structure_id, freq, indic_is, unit, ind_type, geo, time_period)
);
