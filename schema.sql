-- Global Economic Intelligence Platform: raw storage for WTO Timeseries API ingestion.
-- Safe to run repeatedly. The staging, core and marts schemas are built by dbt (see dbt/).

CREATE SCHEMA IF NOT EXISTS raw;

-- One row per distinct download. sha256 (over the parsed rows) makes reruns idempotent.
CREATE TABLE IF NOT EXISTS raw.files (
    file_id         serial PRIMARY KEY,
    source          text        NOT NULL,          -- 'wto'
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
