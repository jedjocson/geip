-- Global Economic Intelligence Platform: raw storage for World Bank CSV and FRED ingestion.
-- Safe to run repeatedly. The core, staging and marts schemas are built by dbt (see dbt/).

CREATE SCHEMA IF NOT EXISTS raw;

-- One row per source file we have seen. sha256 makes reruns idempotent.
CREATE TABLE IF NOT EXISTS raw.files (
    file_id         serial PRIMARY KEY,
    source          text        NOT NULL,          -- 'worldbank' or 'fred'
    path            text        NOT NULL,
    sha256          char(64)    NOT NULL UNIQUE,
    source_updated  date,                          -- World Bank "Last Updated Date"; FRED last_updated
    ingested_at     timestamptz NOT NULL DEFAULT now(),
    status          text        NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'loaded', 'failed')),
    rows_parsed     integer,
    rows_loaded     integer,
    error           text
);

-- Every non-null value in every file, unfiltered, exactly as parsed.
-- This is the preserved raw copy; dbt derives the core tables from it.
CREATE TABLE IF NOT EXISTS raw.observations (
    file_id         integer NOT NULL REFERENCES raw.files(file_id) ON DELETE CASCADE,
    country_code    text    NOT NULL,
    country_name    text    NOT NULL,
    indicator_code  text    NOT NULL,
    year            integer NOT NULL,
    value           double precision NOT NULL,
    PRIMARY KEY (file_id, country_code, indicator_code, year)
);

-- Country and indicator metadata exactly as in the files' Metadata_* CSVs, one set per file.
CREATE TABLE IF NOT EXISTS raw.country_meta (
    file_id         integer NOT NULL REFERENCES raw.files(file_id) ON DELETE CASCADE,
    country_code    text    NOT NULL,
    table_name      text,
    region          text,
    income_group    text,
    special_notes   text,
    PRIMARY KEY (file_id, country_code)
);

CREATE TABLE IF NOT EXISTS raw.indicator_meta (
    file_id         integer NOT NULL REFERENCES raw.files(file_id) ON DELETE CASCADE,
    indicator_code  text    NOT NULL,
    indicator_name  text,
    source_note     text,
    source_org      text,
    PRIMARY KEY (file_id, indicator_code)
);

-- FRED (ingest_fred.py): one file per series. The series metadata exactly as FRED gave it.
CREATE TABLE IF NOT EXISTS raw.fred_series (
    file_id             integer PRIMARY KEY REFERENCES raw.files(file_id) ON DELETE CASCADE,
    series_id           text    NOT NULL,
    title               text,
    units               text,
    frequency           text,                      -- e.g. 'Monthly'
    seasonal_adjustment text,
    last_updated        text,                      -- e.g. '2026-11-04 07:50:03-06'
    notes               text
);

-- Every non-missing FRED value, one row per series and date (the first day of the period).
CREATE TABLE IF NOT EXISTS raw.fred_observations (
    file_id         integer NOT NULL REFERENCES raw.files(file_id) ON DELETE CASCADE,
    series_id       text    NOT NULL,
    obs_date        date    NOT NULL,
    value           double precision NOT NULL,
    PRIMARY KEY (file_id, obs_date)
);
