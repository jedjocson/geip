-- Global Economic Intelligence Platform: raw storage for WTO Timeseries API and Eurostat ingestion, and for
-- the lead files (People Data Labs companies, the LinkedIn checklist, SerpApi searches) loaded by ingest_leads.py.
-- Safe to run repeatedly. The staging, core and marts schemas are built by dbt (see dbt/).

-- ingest_wto.py and ingest_eurostat.py may both apply this file at once (parallel workflow jobs);
-- concurrent CREATE ... IF NOT EXISTS can still collide, so take a lock held until commit.
SELECT pg_advisory_xact_lock(hashtext('geip.schema.sql'));

CREATE SCHEMA IF NOT EXISTS raw;

-- One row per distinct download. sha256 (over the parsed rows) makes reruns idempotent.
CREATE TABLE IF NOT EXISTS raw.files (
    file_id         serial PRIMARY KEY,
    source          text        NOT NULL,          -- wto, eurostat, pdl, linkedin_checks or serpapi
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
-- Datasets have different dimensions (tin00098: indic_is, unit, ind_type; isoc_bde15ag: nace_r2;
-- isoc_eb_ain2: size_emp, nace_r2, indic_is, unit; lc_lci_lev: unit, lcstruct, nace_r2);
-- the columns a dataset doesn't have are NULL. dbt maps the geo codes to ISO3.
CREATE TABLE IF NOT EXISTS raw.eurostat_observations (
    file_id             integer NOT NULL REFERENCES raw.files(file_id) ON DELETE CASCADE,
    structure           text,
    structure_id        text    NOT NULL,   -- e.g. ESTAT:TIN00098(1.0)
    structure_name      text,
    freq                text    NOT NULL,
    freq_label          text,
    indic_is            text,
    indic_is_label      text,
    unit                text,
    unit_label          text,
    ind_type            text,
    ind_type_label      text,
    size_emp            text,               -- e.g. GE10 (10 persons employed or more)
    size_emp_label      text,
    lcstruct            text,               -- labour cost component, e.g. D11 (wages and salaries)
    lcstruct_label      text,
    nace_r2             text,               -- e.g. ICT, C_ICT (ICT manufacturing), G-U_ICT (ICT services)
    nace_r2_label       text,
    geo                 text    NOT NULL,   -- Eurostat code: EL is Greece, UK the United Kingdom
    geo_label           text,
    time_period         text    NOT NULL,   -- SDMX period, '2024' for annual data
    time_period_label   text,
    obs_value           double precision,
    obs_value_label     text,
    obs_flag            text,               -- e.g. b = break in time series
    obs_flag_label      text,
    conf_status         text,
    conf_status_label   text
);

-- Databases created when this table held tin00098 only: add the nace_r2 columns and swap the
-- primary key (its columns had to be NOT NULL) for the unique index below. No-ops afterwards.
ALTER TABLE raw.eurostat_observations
    ADD COLUMN IF NOT EXISTS nace_r2 text,
    ADD COLUMN IF NOT EXISTS nace_r2_label text,
    DROP CONSTRAINT IF EXISTS eurostat_observations_pkey,
    ALTER COLUMN indic_is DROP NOT NULL,
    ALTER COLUMN unit DROP NOT NULL,
    ALTER COLUMN ind_type DROP NOT NULL;

-- Databases created before isoc_eb_ain2 or lc_lci_lev: add the size_emp and lcstruct columns. The
-- unique index below replaces eurostat_observations_key and eurostat_observations_series_key, which
-- didn't cover them. No-ops afterwards.
ALTER TABLE raw.eurostat_observations
    ADD COLUMN IF NOT EXISTS size_emp text,
    ADD COLUMN IF NOT EXISTS size_emp_label text,
    ADD COLUMN IF NOT EXISTS lcstruct text,
    ADD COLUMN IF NOT EXISTS lcstruct_label text;
DROP INDEX IF EXISTS raw.eurostat_observations_key;
DROP INDEX IF EXISTS raw.eurostat_observations_series_key;

-- One row per series and period in each download, whichever dimensions the dataset has. A new
-- dimension column needs a new index name here (and the old name dropped above).
CREATE UNIQUE INDEX IF NOT EXISTS eurostat_observations_dims_key ON raw.eurostat_observations (
    file_id, structure_id, freq, coalesce(indic_is, ''), coalesce(unit, ''), coalesce(ind_type, ''),
    coalesce(size_emp, ''), coalesce(lcstruct, ''), coalesce(nace_r2, ''), geo, time_period
);

-- Earlier versions of notify_slack.py tracked reported downloads here; it now compares the wide mart
-- with a snapshot (notify schema). No-op afterwards.
ALTER TABLE raw.files DROP COLUMN IF EXISTS notified_at;

-- When the lead files (ingest_leads.py) were last saved on disk: their newest version is the one with the
-- latest modified_at, not the latest load. NULL for WTO and Eurostat downloads. No-op afterwards.
ALTER TABLE raw.files ADD COLUMN IF NOT EXISTS modified_at timestamptz;

-- Every row of datasources/pdl/companies.csv (fetch_pdl.py), as text, exactly as in the CSV (empty
-- fields as NULL). Each version of the file is one raw.files row (source pdl).
CREATE TABLE IF NOT EXISTS raw.pdl_companies (
    file_id         integer NOT NULL REFERENCES raw.files(file_id) ON DELETE CASCADE,
    id              text    NOT NULL,       -- PDL company id
    name            text,
    website         text,
    linkedin_url    text,                   -- as PDL stores it: linkedin.com/company/<slug>
    industry        text,
    size            text,                   -- employee range, e.g. 1-10
    founded         text,
    country         text,                   -- lowercase English name, e.g. united kingdom
    PRIMARY KEY (file_id, id)
);

-- Every row of datasources/pdl/linkedin_checks.csv, the LinkedIn check done by hand (linkedin_checks.py).
-- Company facts only. Each saved version of the file is one raw.files row (source linkedin_checks).
CREATE TABLE IF NOT EXISTS raw.linkedin_checks (
    file_id                 integer NOT NULL REFERENCES raw.files(file_id) ON DELETE CASCADE,
    pdl_id                  text    NOT NULL,
    name                    text,
    country                 text,
    linkedin_url            text,
    linkedin_page           text,       -- exists, gone, wrong_company; NULL = not checked yet
    website_on_linkedin     text,
    last_activity           text,       -- 2026-11 or 2026-11-20
    employees_on_linkedin   integer,
    notes                   text,
    checked_by              text,
    checked_at              date,
    PRIMARY KEY (file_id, pdl_id)
);

-- Every SerpApi response (fetch_serpapi.py), unchanged: one raw.files row (source serpapi) and one row
-- here per datasources/serpapi/<pdl_id>/<endpoint>.json version.
CREATE TABLE IF NOT EXISTS raw.serpapi_results (
    file_id         integer PRIMARY KEY REFERENCES raw.files(file_id) ON DELETE CASCADE,
    pdl_id          text    NOT NULL,
    endpoint        text    NOT NULL CHECK (endpoint IN ('search', 'maps')),
    response        jsonb   NOT NULL
);
