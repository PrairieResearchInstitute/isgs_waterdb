-- =====================================================================================
-- ISGS Wetlands Monitoring Data Warehouse — dimensional schema (DuckDB >= 1.1)
-- Source: 296 "Graph_Project_NNN.xlsx" exports (see dw_design/reconciliation_log.md)
--
-- Layers
--   raw    : every row of every workbook, untouched except for type casting + lineage (all versions kept)
--   stg    : normalised & unpivoted rows (codes cleaned, statuses split, dates fixed), still all versions
--   dw     : conformed dimensions + reconciled facts (one row per real-world observation)
--   mart   : derived views / aggregates for hydrology criteria, graphs, cross-site analytics, QA
--   audit  : load batches, version conflicts, anomalies, reconciliation rules
--
-- Conventions
--   * Units: lengths/elevations in metres (m), temperature in °C, precipitation in inches (in) with a
--     generated mm column, specific conductance µS/cm, turbidity NTU, barometric pressure in m of H2O.
--   * Sign: depth_to_water_m = ground_surface_elev_m - water_level_elev_m
--           (> 0 water below ground; < 0 water above ground = ponding depth).
--   * Timestamps are TIMESTAMP (no zone) in the loggers' local clock time (TO CONFIRM: CST all year vs CST/CDT).
--   * Monitoring year (MY) = Sep 1 .. Aug 31, named after the year in which it ends (MY2015 = 2014-09-01..2015-08-31).
--   * Surrogate keys are INTEGER; natural keys are kept alongside and are UNIQUE.
--   * FK constraints are declared on small tables only; large facts document their FKs in comments
--     (DuckDB FK enforcement slows bulk loads and blocks UPDATE/DELETE of referenced rows).
--   * Logger WLE / DTW are NOT stored: views compute them from the raw water level (WL) and the
--     elevation history tables, so a re-survey only needs new history rows (no fact reload). (Rule R-03)
-- =====================================================================================

CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS stg;
CREATE SCHEMA IF NOT EXISTS dw;
CREATE SCHEMA IF NOT EXISTS mart;
CREATE SCHEMA IF NOT EXISTS audit;

-- -------------------------------------------------------------------------------------
-- AUDIT / LINEAGE
-- -------------------------------------------------------------------------------------
CREATE SEQUENCE IF NOT EXISTS audit.seq_load_batch;
CREATE TABLE IF NOT EXISTS audit.load_batch (
    load_batch_id      INTEGER PRIMARY KEY DEFAULT nextval('audit.seq_load_batch'),
    started_at         TIMESTAMP NOT NULL DEFAULT current_timestamp,
    finished_at        TIMESTAMP,
    source_root        VARCHAR,
    n_files            INTEGER,
    status             VARCHAR CHECK (status IN ('running','succeeded','failed')),
    notes              VARCHAR
);

CREATE TABLE IF NOT EXISTS dw.dim_source_file (
    source_file_key    INTEGER PRIMARY KEY,
    file_path          VARCHAR NOT NULL UNIQUE,      -- relative to export root, e.g. 20140901_20150831/Graph_Project_082.xlsx
    folder_name        VARCHAR NOT NULL,
    isgs_project_num   SMALLINT NOT NULL,
    query_window_start DATE,                         -- parsed from folder name (query window, NOT data extent)
    query_window_end   DATE,
    workbook_created   TIMESTAMP,                    -- docProps/core.xml dcterms:created (UTC)
    workbook_modified  TIMESTAMP,                    -- docProps/core.xml dcterms:modified (UTC) => export version order
    created_by         VARCHAR,
    last_modified_by   VARCHAR,
    variant            VARCHAR NOT NULL CHECK (variant IN ('standard','archive','baro_variant')),
    precedence_rank    SMALLINT NOT NULL,            -- 1 = preferred version within the project (rule R-01)
    file_sha256        VARCHAR,
    load_batch_id      INTEGER REFERENCES audit.load_batch(load_batch_id)
);

CREATE TABLE IF NOT EXISTS audit.reconciliation_rule (
    rule_id            VARCHAR PRIMARY KEY,          -- e.g. R-01
    title              VARCHAR NOT NULL,
    description        VARCHAR NOT NULL,
    applies_to         VARCHAR
);

CREATE TABLE IF NOT EXISTS audit.value_conflict (     -- one row per (observation key, competing version, attribute)
    fact_table         VARCHAR NOT NULL,             -- 'fact_logger_water_level' | 'fact_manual_water_reading' | ...
    natural_key        VARCHAR NOT NULL,             -- e.g. '82|24L|L|2014-10-08 15:00:00'
    source_file_key    INTEGER NOT NULL,
    attribute          VARCHAR NOT NULL,             -- 'wl','wle','dtw','status',...
    value_num          DOUBLE,
    value_text         VARCHAR,
    is_selected        BOOLEAN NOT NULL,             -- version kept in dw
    rule_id            VARCHAR,
    load_batch_id      INTEGER
);

CREATE TABLE IF NOT EXISTS audit.anomaly (
    anomaly_id         BIGINT,
    fact_table         VARCHAR NOT NULL,
    natural_key        VARCHAR NOT NULL,
    check_code         VARCHAR NOT NULL,             -- e.g. 'WLE_LT_50', 'SOIL_TEMP_RANGE', 'PRECIP_DAY_GT_6IN'
    observed_value     DOUBLE,
    action             VARCHAR NOT NULL CHECK (action IN ('flagged','excluded','corrected')),
    detail             VARCHAR,
    load_batch_id      INTEGER
);

-- -------------------------------------------------------------------------------------
-- RAW  (one table per sheet family; all versions; lineage on every row)
-- -------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS raw.manual_reading (          -- WLE_GW / DTW_GW / WLE_SW / DTW_SW (wide sheets unpivoted)
    source_file_key    INTEGER NOT NULL,
    sheet_name         VARCHAR NOT NULL,
    layout             VARCHAR NOT NULL,             -- 'wide' (DT, ISGS_Num, <station cols>) | 'long' (ISGS Num, Code, Date, Time, LevelX, Status, Note)
    isgs_num_raw       VARCHAR,
    code_raw           VARCHAR,
    date_raw           VARCHAR,
    time_raw           VARCHAR,
    level_raw          VARCHAR,                      -- number, or status text in the wide layout
    status_raw         VARCHAR,
    note_raw           VARCHAR,
    load_batch_id      INTEGER
);

CREATE TABLE IF NOT EXISTS raw.logger_reading (          -- GWl / SWl / GWlq / SWlq
    source_file_key    INTEGER NOT NULL,
    sheet_name         VARCHAR NOT NULL,
    isgs_num_raw       VARCHAR,
    code_raw           VARCHAR,
    obs_ts             TIMESTAMP,
    wl DOUBLE, wle DOUBLE, dtw DOUBLE, temp_c DOUBLE,
    spc DOUBLE, tds DOUBLE, trb DOUBLE, do_mgl DOUBLE, do_pct DOUBLE, orp DOUBLE, ph DOUBLE,
    visit_date         DATE,
    dl_time            VARCHAR,
    note_raw           VARCHAR,
    load_batch_id      INTEGER
);

CREATE TABLE IF NOT EXISTS raw.soil_moisture_reading (   -- STMl
    source_file_key INTEGER NOT NULL, code_raw VARCHAR, obs_ts TIMESTAMP,
    level1 DOUBLE, level2 DOUBLE, level3 DOUBLE, level4 DOUBLE, level5 DOUBLE, temp_c DOUBLE,
    visit_date DATE, dl_time VARCHAR, load_batch_id INTEGER
);
CREATE TABLE IF NOT EXISTS raw.baro_reading (            -- RD_BARl (columns Baro/T or Level/Temperature)
    source_file_key INTEGER NOT NULL, code_raw VARCHAR, obs_ts TIMESTAMP, baro_m_h2o DOUBLE, temp_c DOUBLE,
    visit_date DATE, dl_time VARCHAR, load_batch_id INTEGER
);
CREATE TABLE IF NOT EXISTS raw.precip_tip (              -- PPTl
    source_file_key INTEGER NOT NULL, code_raw VARCHAR, obs_ts TIMESTAMP, depth_in DOUBLE,
    visit_date DATE, dl_time VARCHAR, load_batch_id INTEGER
);
CREATE TABLE IF NOT EXISTS raw.precip_total (            -- PPTl-Da / PPTl-Mo / PPTl-Yr
    source_file_key INTEGER NOT NULL, sheet_name VARCHAR NOT NULL, code_raw VARCHAR, period_raw VARCHAR, total_in DOUBLE,
    load_batch_id INTEGER
);
CREATE TABLE IF NOT EXISTS raw.site_visit (              -- RD_VST
    source_file_key INTEGER NOT NULL, isgs_num_raw VARCHAR, visit_date DATE, crew_raw VARCHAR, note_raw VARCHAR, load_batch_id INTEGER
);
CREATE TABLE IF NOT EXISTS raw.soil_temperature (        -- RD_ST (wide, unpivoted)
    source_file_key INTEGER NOT NULL, isgs_num_raw VARCHAR, code_raw VARCHAR, obs_date DATE, value_raw VARCHAR, load_batch_id INTEGER
);

-- -------------------------------------------------------------------------------------
-- DIMENSIONS
-- -------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dw.dim_date (
    date_key                 INTEGER PRIMARY KEY,    -- yyyymmdd
    full_date                DATE NOT NULL UNIQUE,
    year                     SMALLINT, quarter TINYINT, month TINYINT, month_name VARCHAR, day_of_month TINYINT,
    day_of_year              SMALLINT, iso_week TINYINT, day_of_week TINYINT, day_name VARCHAR, is_weekend BOOLEAN,
    monitoring_year          SMALLINT NOT NULL,      -- Sep 1 .. Aug 31, named by ending year
    monitoring_year_label    VARCHAR NOT NULL,       -- 'Sep. 1, 2014 - Aug. 31, 2015' (matches PPTl-Yr labels)
    month_of_monitoring_year TINYINT NOT NULL,       -- Sep = 1 .. Aug = 12
    met_season               VARCHAR                 -- DJF / MAM / JJA / SON
);

CREATE TABLE IF NOT EXISTS dw.dim_project (
    project_key             INTEGER PRIMARY KEY,
    isgs_project_num        SMALLINT NOT NULL UNIQUE, -- "Graph_Project_049" -> 49
    project_name            VARCHAR,                 -- [ref data pending]
    idot_district           VARCHAR,                 -- [ref data pending]
    county                  VARCHAR,                 -- [ref data pending]
    latitude                DOUBLE,                  -- [ref data pending]
    longitude               DOUBLE,                  -- [ref data pending]
    project_type            VARCHAR,                 -- [ref data pending]
    first_obs_date          DATE,                    -- derived
    last_obs_date           DATE,                    -- derived
    monitoring_status       VARCHAR                  -- active / ended (derived, overridable)
);

CREATE TABLE IF NOT EXISTS dw.dim_site (                 -- sub-area of a project (e.g. Project 99 sites 1, 2, 5, 6, 7)
    site_key                INTEGER PRIMARY KEY,
    project_key             INTEGER NOT NULL REFERENCES dw.dim_project(project_key),
    site_code               VARCHAR NOT NULL,        -- 'MAIN' when the project has no sub-sites
    site_name               VARCHAR,                 -- [ref data pending]
    latitude DOUBLE, longitude DOUBLE,               -- [ref data pending]
    UNIQUE (project_key, site_code)
);

CREATE TABLE IF NOT EXISTS dw.dim_station (              -- monitoring location (well, gauge, rain gauge, baro, soil probe)
    station_key             INTEGER PRIMARY KEY,
    project_key             INTEGER NOT NULL REFERENCES dw.dim_project(project_key),
    site_key                INTEGER NOT NULL REFERENCES dw.dim_site(site_key),
    station_code            VARCHAR NOT NULL,        -- normalised code w/o instrument suffix: '14SR', '09-05SR', 'AR2', 'RG53', 'STM53', 'BARO74'
    station_kind            VARCHAR NOT NULL CHECK (station_kind IN
                              ('GW_WELL','SW_GAUGE','RAIN_GAUGE','BAROMETER','SOIL_MOISTURE','SOIL_TEMPERATURE')),
    code_prefix             VARCHAR,                 -- '09' in 09-05SR, '2' in 2-4S (meaning per project: open question)
    nest_number             VARCHAR,                 -- '14' for 14L/14M/14S/14SR (wells of one nest)
    depth_class             VARCHAR,                 -- VS / S / M / L / U (GW only)
    depth_class_desc        VARCHAR,                 -- [ref data pending]
    replacement_seq         TINYINT NOT NULL DEFAULT 0, -- 0 original, 1 = R, 2 = R2, 3 = R3 ...
    predecessor_station_key INTEGER,                 -- 14SR -> 14S, AR2 -> AR
    well_depth_m            DOUBLE,                  -- [ref data pending]
    screen_top_m            DOUBLE,                  -- [ref data pending]
    screen_bottom_m         DOUBLE,                  -- [ref data pending]
    latitude DOUBLE, longitude DOUBLE,               -- [ref data pending]
    install_date            DATE,                    -- [ref data pending]
    decommission_date       DATE,                    -- [ref data pending]
    first_obs_date          DATE,                    -- derived
    last_obs_date           DATE,                    -- derived
    UNIQUE (project_key, station_code, station_kind)
);

CREATE TABLE IF NOT EXISTS dw.station_code_alias (       -- every raw code seen in the exports -> station (rule R-02)
    project_key             INTEGER NOT NULL,
    code_raw                VARCHAR NOT NULL,        -- '11-1 VS', '11-01VS', '14SR_M', '14SR_L', 'ST_13S'
    station_key             INTEGER NOT NULL REFERENCES dw.dim_station(station_key),
    instrument_type_code    VARCHAR,                 -- decoded suffix (M, L, DVR, ...)
    first_seen_file_key     INTEGER,
    last_seen_file_key      INTEGER,
    PRIMARY KEY (project_key, code_raw)
);

CREATE TABLE IF NOT EXISTS dw.dim_instrument_type (
    instrument_type_key     INTEGER PRIMARY KEY,
    instrument_type_code    VARCHAR NOT NULL UNIQUE, -- M, STAFF, L, L2, DVR, INS, AQT, AXM, DEC, TB, SOL, THERM, STM
    method                  VARCHAR NOT NULL CHECK (method IN ('manual','logger')),
    manufacturer            VARCHAR,                 -- assumed from suffix, to confirm
    model_family            VARCHAR,
    description             VARCHAR
);

CREATE TABLE IF NOT EXISTS dw.dim_deployment (           -- one logger record segment closed by a download visit
    deployment_key          INTEGER PRIMARY KEY,
    station_key             INTEGER NOT NULL REFERENCES dw.dim_station(station_key),
    instrument_type_key     INTEGER NOT NULL REFERENCES dw.dim_instrument_type(instrument_type_key),
    download_date           DATE,                    -- "Visit Date" column of logger sheets
    download_time           TIME,                    -- "DL Time"
    first_obs_ts            TIMESTAMP,
    last_obs_ts             TIMESTAMP,
    n_observations          INTEGER,
    nominal_interval_min    SMALLINT,                -- 15 / 30 / 60 / 180
    baro_compensation       VARCHAR NOT NULL DEFAULT 'standard', -- 'standard' | 'EC25' | 'SwanRd' (Project 77, MY2017)
    logger_serial           VARCHAR,                 -- [ref data pending]
    UNIQUE (station_key, instrument_type_key, download_date, baro_compensation)
);

CREATE TABLE IF NOT EXISTS dw.dim_read_status (          -- outcome of a manual reading
    read_status_key         SMALLINT PRIMARY KEY,
    status_code             VARCHAR NOT NULL UNIQUE,
    status_text             VARCHAR NOT NULL,        -- as written in the source, e.g. 'Read - dry'
    was_read                BOOLEAN NOT NULL,
    has_numeric_value       BOOLEAN NOT NULL,
    hydro_interpretation    VARCHAR NOT NULL         -- 'MEASURED' | 'BELOW_WELL_BOTTOM' (censored dry) | 'AT_WELL_BOTTOM' | 'UNKNOWN'
);

CREATE TABLE IF NOT EXISTS dw.dim_qa_flag (              -- junk dimension built from logger "Note" text (rule R-06)
    qa_flag_key             INTEGER PRIMARY KEY,     -- 0 = no flag
    note_text               VARCHAR NOT NULL UNIQUE, -- original note ('' for none)
    category                VARCHAR NOT NULL,        -- NONE, DRY_BELOW_THRESHOLD, PARAM_AE, FROZEN, TURBIDITY_FILTER,
                                                     -- SPC_EXCLUDED, NEGATIVE_WL, FLATLINE, SENSOR_ISSUE, OTHER
    threshold_m             DOUBLE,                  -- parsed dry threshold, e.g. 0.05
    value_excluded          BOOLEAN NOT NULL,        -- source blanked the value(s)
    hydro_interpretation    VARCHAR NOT NULL,        -- 'MEASURED' | 'BELOW_SENSOR' (censored dry) | 'UNKNOWN'
    reviewed                BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS dw.dim_parameter (
    parameter_key           SMALLINT PRIMARY KEY,
    parameter_code          VARCHAR NOT NULL UNIQUE,
    parameter_name          VARCHAR NOT NULL,
    unit                    VARCHAR NOT NULL,
    source_column           VARCHAR
);

CREATE TABLE IF NOT EXISTS dw.dim_sensor_position (      -- soil-moisture probe position (Level1..Level5)
    sensor_position_key     TINYINT PRIMARY KEY,     -- 0 = not applicable
    position_no             TINYINT NOT NULL,
    depth_cm                DOUBLE                   -- [ref data pending]
);

CREATE TABLE IF NOT EXISTS dw.dim_crew_member (
    crew_member_key         INTEGER PRIMARY KEY,
    initials                VARCHAR NOT NULL UNIQUE, -- 'ETP', 'KLS', ...
    full_name               VARCHAR                  -- [ref data pending]
);

CREATE TABLE IF NOT EXISTS dw.dim_visit (                -- a field visit to a project on a date
    visit_key               INTEGER PRIMARY KEY,
    project_key             INTEGER NOT NULL REFERENCES dw.dim_project(project_key),
    visit_date              DATE NOT NULL,
    visit_note              VARCHAR,
    origin                  VARCHAR NOT NULL CHECK (origin IN ('RD_VST','logger_download','manual_reading')),
    UNIQUE (project_key, visit_date)
);

CREATE TABLE IF NOT EXISTS dw.bridge_visit_crew (
    visit_key               INTEGER NOT NULL REFERENCES dw.dim_visit(visit_key),
    crew_member_key         INTEGER NOT NULL REFERENCES dw.dim_crew_member(crew_member_key),
    PRIMARY KEY (visit_key, crew_member_key)
);

-- Elevation history (Type 2, range-joined by the views; extended/replaced by survey data when available)
CREATE TABLE IF NOT EXISTS dw.station_elevation_history (
    station_elev_id         INTEGER PRIMARY KEY,
    station_key             INTEGER NOT NULL REFERENCES dw.dim_station(station_key),
    valid_from_date         DATE NOT NULL,
    valid_to_date           DATE NOT NULL DEFAULT DATE '9999-12-31',  -- exclusive
    ground_surface_elev_m   DOUBLE,                  -- derived as WLE + DTW of preferred export, or from survey
    measuring_point_elev_m  DOUBLE,                  -- top of casing / staff zero [ref data pending]
    stickup_m               DOUBLE,                  -- [ref data pending]
    origin                  VARCHAR NOT NULL CHECK (origin IN ('derived_from_export','survey','manual_override')),
    n_supporting_readings   INTEGER,
    source_file_key         INTEGER,
    is_current              BOOLEAN NOT NULL
);

CREATE TABLE IF NOT EXISTS dw.sensor_offset_history (
    sensor_offset_id        INTEGER PRIMARY KEY,
    station_key             INTEGER NOT NULL REFERENCES dw.dim_station(station_key),
    instrument_type_key     INTEGER NOT NULL REFERENCES dw.dim_instrument_type(instrument_type_key),
    valid_from_ts           TIMESTAMP NOT NULL,
    valid_to_ts             TIMESTAMP NOT NULL DEFAULT TIMESTAMP '9999-12-31 00:00:00', -- exclusive
    sensor_reference_elev_m DOUBLE NOT NULL,         -- elevation of the logger's zero = WLE - WL
    origin                  VARCHAR NOT NULL CHECK (origin IN ('derived_from_export','survey','manual_override')),
    n_supporting_obs        INTEGER,
    source_file_key         INTEGER
);

CREATE TABLE IF NOT EXISTS dw.dim_hydrology_criterion (  -- configurable wetland-hydrology test
    criterion_key           SMALLINT PRIMARY KEY,
    criterion_code          VARCHAR NOT NULL UNIQUE,
    depth_threshold_m       DOUBLE NOT NULL,         -- 0.30 = water within 30 cm (12 in) of the surface
    min_pct_growing_season  DOUBLE,                  -- 5.0 / 12.5
    min_consecutive_days    SMALLINT,                -- 14
    reference               VARCHAR
);

CREATE TABLE IF NOT EXISTS dw.growing_season (           -- per project & year [ref data pending]
    project_key             INTEGER NOT NULL REFERENCES dw.dim_project(project_key),
    calendar_year           SMALLINT NOT NULL,
    start_date              DATE NOT NULL,
    end_date                DATE NOT NULL,
    method                  VARCHAR NOT NULL,        -- 'WETS_28F_50PCT', 'SOIL_TEMP_5C', 'manual'
    PRIMARY KEY (project_key, calendar_year)
);

-- -------------------------------------------------------------------------------------
-- FACTS
-- -------------------------------------------------------------------------------------

-- F1  Manual water-level reading.  Grain: one station x one reading date.
CREATE TABLE IF NOT EXISTS dw.fact_manual_water_reading (
    date_key                INTEGER NOT NULL,        -- -> dim_date
    station_key             INTEGER NOT NULL,        -- -> dim_station (GW_WELL | SW_GAUGE)
    project_key             INTEGER NOT NULL,        -- -> dim_project
    visit_key               INTEGER,                 -- -> dim_visit
    instrument_type_key     INTEGER NOT NULL,        -- -> dim_instrument_type (M | STAFF)
    read_status_key         SMALLINT NOT NULL,       -- -> dim_read_status
    reading_time            TIME,                    -- only in the newer long-layout sheets
    water_level_elev_m      DOUBLE,                  -- WLE from the preferred version
    depth_to_water_m        DOUBLE,                  -- DTW from the preferred version
    reading_note            VARCHAR,
    source_file_key         INTEGER NOT NULL,        -- version selected (rule R-01)
    n_source_versions       SMALLINT NOT NULL,       -- how many exports contained this reading
    has_version_conflict    BOOLEAN NOT NULL,
    load_batch_id           INTEGER,
    PRIMARY KEY (station_key, date_key)
);

-- F2  Logger water level (GWl, SWl and the level part of GWlq/SWlq).
--     Grain: one station x one instrument type x one timestamp (x baro-compensation variant via deployment).
CREATE TABLE IF NOT EXISTS dw.fact_logger_water_level (
    obs_ts                  TIMESTAMP NOT NULL,
    date_key                INTEGER NOT NULL,        -- -> dim_date
    station_key             INTEGER NOT NULL,        -- -> dim_station
    project_key             INTEGER NOT NULL,        -- -> dim_project
    instrument_type_key     INTEGER NOT NULL,        -- -> dim_instrument_type (L, L2, DVR, INS, AQT, AXM)
    deployment_key          INTEGER,                 -- -> dim_deployment
    qa_flag_key             INTEGER NOT NULL DEFAULT 0, -- -> dim_qa_flag
    water_level_m           DOUBLE,                  -- WL: compensated water column above the sensor (raw measure)
    water_temp_c            DOUBLE,
    source_file_key         INTEGER NOT NULL,        -- version selected (rule R-01)
    n_source_versions       SMALLINT NOT NULL,
    has_version_conflict    BOOLEAN NOT NULL,        -- WL or derived values differed between exports
    load_batch_id           INTEGER
);

-- F3  Other sensor time series, long format.
--     Grain: station x instrument x timestamp x parameter x sensor position.
--     Water quality (SpC, turbidity, ...), soil moisture (VWC by position) and probe temperature,
--     barometric pressure and baro-logger temperature.
CREATE TABLE IF NOT EXISTS dw.fact_sensor_reading (
    obs_ts                  TIMESTAMP NOT NULL,
    date_key                INTEGER NOT NULL,
    station_key             INTEGER NOT NULL,
    project_key             INTEGER NOT NULL,
    instrument_type_key     INTEGER NOT NULL,
    parameter_key           SMALLINT NOT NULL,       -- -> dim_parameter
    sensor_position_key     TINYINT NOT NULL DEFAULT 0, -- -> dim_sensor_position
    deployment_key          INTEGER,
    qa_flag_key             INTEGER NOT NULL DEFAULT 0,
    value                   DOUBLE,
    source_file_key         INTEGER NOT NULL,
    n_source_versions       SMALLINT NOT NULL,
    load_batch_id           INTEGER
);

-- F4  Precipitation tips (transaction grain).  Grain: rain gauge x tip timestamp.
CREATE TABLE IF NOT EXISTS dw.fact_precip_tip (
    obs_ts                  TIMESTAMP NOT NULL,
    date_key                INTEGER NOT NULL,
    station_key             INTEGER NOT NULL,        -- RAIN_GAUGE
    project_key             INTEGER NOT NULL,
    deployment_key          INTEGER,
    depth_in                DOUBLE NOT NULL,         -- 0.01 in per tip
    source_file_key         INTEGER NOT NULL,
    load_batch_id           INTEGER,
    PRIMARY KEY (station_key, obs_ts)
);

-- F5  Daily precipitation (periodic snapshot).  Grain: rain gauge x day.
CREATE TABLE IF NOT EXISTS dw.fact_precip_daily (
    date_key                INTEGER NOT NULL,
    station_key             INTEGER NOT NULL,
    project_key             INTEGER NOT NULL,
    instrument_type_key     INTEGER NOT NULL,        -- TB | SOL
    precip_in               DOUBLE NOT NULL,
    precip_mm               DOUBLE GENERATED ALWAYS AS (precip_in * 25.4) VIRTUAL,
    n_tips                  INTEGER,                 -- when derived from tips
    derivation              VARCHAR NOT NULL CHECK (derivation IN ('from_tips','export_daily')),
    is_suspect              BOOLEAN NOT NULL DEFAULT FALSE, -- e.g. > 6 in/day
    source_file_key         INTEGER NOT NULL,
    load_batch_id           INTEGER,
    PRIMARY KEY (station_key, date_key)
);

-- F6  Manual soil temperature (RD_ST).  Grain: station x date.
CREATE TABLE IF NOT EXISTS dw.fact_soil_temperature_manual (
    date_key                INTEGER NOT NULL,
    station_key             INTEGER NOT NULL,        -- the well location where soil temperature was taken
    project_key             INTEGER NOT NULL,
    read_status_key         SMALLINT NOT NULL,
    soil_temp_c             DOUBLE,
    source_file_key         INTEGER NOT NULL,
    PRIMARY KEY (station_key, date_key)
);

-- F7  Site visit (factless + derived counts).  Grain: project x visit date.
CREATE TABLE IF NOT EXISTS dw.fact_site_visit (
    visit_key               INTEGER PRIMARY KEY,
    date_key                INTEGER NOT NULL,
    project_key             INTEGER NOT NULL,
    n_crew                  SMALLINT,
    n_stations_read         SMALLINT,                -- manual readings with was_read
    n_stations_not_read     SMALLINT,
    n_loggers_downloaded    SMALLINT                 -- deployments closed on this date
);

-- -------------------------------------------------------------------------------------
-- VIEWS: derived elevations (rule R-03)
-- -------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW dw.v_logger_water_level AS
SELECT f.*,
       so.sensor_reference_elev_m,
       f.water_level_m + so.sensor_reference_elev_m                               AS water_level_elev_m,
       se.ground_surface_elev_m,
       se.ground_surface_elev_m - (f.water_level_m + so.sensor_reference_elev_m)  AS depth_to_water_m
FROM dw.fact_logger_water_level f
LEFT JOIN dw.sensor_offset_history so
       ON so.station_key = f.station_key AND so.instrument_type_key = f.instrument_type_key
      AND f.obs_ts >= so.valid_from_ts AND f.obs_ts < so.valid_to_ts
LEFT JOIN dw.station_elevation_history se
       ON se.station_key = f.station_key
      AND CAST(f.obs_ts AS DATE) >= se.valid_from_date AND CAST(f.obs_ts AS DATE) < se.valid_to_date;

CREATE OR REPLACE VIEW dw.v_manual_water_reading AS
SELECT f.*, d.full_date AS reading_date, rs.status_code, rs.was_read, rs.hydro_interpretation,
       se.ground_surface_elev_m,
       coalesce(f.depth_to_water_m, se.ground_surface_elev_m - f.water_level_elev_m) AS depth_to_water_best_m
FROM dw.fact_manual_water_reading f
JOIN dw.dim_date d USING (date_key)
JOIN dw.dim_read_status rs USING (read_status_key)
LEFT JOIN dw.station_elevation_history se
       ON se.station_key = f.station_key AND d.full_date >= se.valid_from_date AND d.full_date < se.valid_to_date;

-- -------------------------------------------------------------------------------------
-- MARTS
-- -------------------------------------------------------------------------------------

-- Hydrograph series for graphs: logger + manual readings on one timeline per station
CREATE OR REPLACE VIEW mart.v_hydrograph AS
SELECT station_key, project_key, obs_ts, 'logger' AS series, water_level_elev_m, depth_to_water_m,
       water_temp_c, qa_flag_key, CAST(NULL AS SMALLINT) AS read_status_key
FROM dw.v_logger_water_level
UNION ALL
SELECT station_key, project_key, CAST(reading_date AS TIMESTAMP) + coalesce(reading_time, TIME '12:00:00'),
       'manual', water_level_elev_m, depth_to_water_best_m, NULL, NULL, read_status_key
FROM dw.v_manual_water_reading;

-- Daily hydrology per station (materialise as a table in production)
CREATE OR REPLACE VIEW mart.v_station_daily_hydrology AS
WITH l AS (
    SELECT v.station_key, v.project_key, v.date_key,
           count(*)                                                         AS n_obs,
           count(v.water_level_m)                                           AS n_valid,
           count(*) FILTER (WHERE q.hydro_interpretation = 'BELOW_SENSOR')  AS n_dry_censored,
           min(v.depth_to_water_m) AS min_dtw_m, avg(v.depth_to_water_m) AS mean_dtw_m, max(v.depth_to_water_m) AS max_dtw_m,
           avg(v.water_level_elev_m) AS mean_wle_m,
           count(*) FILTER (WHERE v.depth_to_water_m <= 0.30)               AS n_within_30cm
    FROM dw.v_logger_water_level v JOIN dw.dim_qa_flag q USING (qa_flag_key)
    GROUP BY ALL)
SELECT l.*,
       n_within_30cm::DOUBLE / nullif(n_valid + n_dry_censored, 0)         AS frac_within_30cm,
       (n_within_30cm::DOUBLE / nullif(n_valid + n_dry_censored, 0)) >= 0.5 AS is_saturated_day  -- tunable rule (open question)
FROM l;

-- Monthly / monitoring-year precipitation (replaces PPTl-Mo and PPTl-Yr sheets)
CREATE OR REPLACE VIEW mart.v_precip_monthly AS
SELECT f.station_key, f.project_key, d.year, d.month, d.monitoring_year,
       sum(f.precip_in) AS precip_in, count(*) AS n_days, bool_or(f.is_suspect) AS has_suspect_day
FROM dw.fact_precip_daily f JOIN dw.dim_date d USING (date_key) GROUP BY ALL;

CREATE OR REPLACE VIEW mart.v_precip_monitoring_year AS
SELECT f.station_key, f.project_key, d.monitoring_year, any_value(d.monitoring_year_label) AS monitoring_year_label,
       sum(f.precip_in) AS precip_in, count(*) AS n_days
FROM dw.fact_precip_daily f JOIN dw.dim_date d USING (date_key) GROUP BY ALL;

-- Growing-season hydroperiod per station, year and criterion (needs dw.growing_season populated)
CREATE OR REPLACE VIEW mart.v_station_hydroperiod AS
WITH days AS (
    SELECT h.station_key, h.project_key, d.full_date, d.year, h.is_saturated_day,
           gs.start_date, gs.end_date
    FROM mart.v_station_daily_hydrology h
    JOIN dw.dim_date d USING (date_key)
    JOIN dw.growing_season gs ON gs.project_key = h.project_key AND gs.calendar_year = d.year
    WHERE d.full_date BETWEEN gs.start_date AND gs.end_date),
runs AS (
    SELECT *, full_date - CAST(row_number() OVER (PARTITION BY station_key, year, is_saturated_day ORDER BY full_date) AS INTEGER) AS grp
    FROM days),
agg AS (
    SELECT station_key, project_key, year,
           any_value(end_date - start_date + 1)               AS gs_days,
           count(*)                                           AS days_with_data,
           count(*) FILTER (WHERE is_saturated_day)           AS days_saturated
    FROM days GROUP BY ALL),
longest AS (
    SELECT station_key, year, max(n) AS longest_saturated_run_days
    FROM (SELECT station_key, year, grp, count(*) AS n FROM runs WHERE is_saturated_day GROUP BY ALL) GROUP BY ALL)
SELECT a.*, coalesce(l.longest_saturated_run_days, 0) AS longest_saturated_run_days,
       100.0 * coalesce(l.longest_saturated_run_days, 0) / a.gs_days AS longest_run_pct_gs,
       100.0 * a.days_with_data / a.gs_days                          AS data_coverage_pct,
       c.criterion_code,
       (c.min_pct_growing_season IS NULL OR 100.0 * coalesce(l.longest_saturated_run_days, 0) / a.gs_days >= c.min_pct_growing_season)
       AND (c.min_consecutive_days IS NULL OR coalesce(l.longest_saturated_run_days, 0) >= c.min_consecutive_days) AS meets_criterion
FROM agg a LEFT JOIN longest l USING (station_key, year)
CROSS JOIN dw.dim_hydrology_criterion c;

-- QA: deployment completeness
CREATE OR REPLACE VIEW mart.v_deployment_qa AS
SELECT dp.*, s.station_code, it.instrument_type_code,
       CAST(datediff('minute', dp.first_obs_ts, dp.last_obs_ts) / nullif(dp.nominal_interval_min, 0) + 1 AS BIGINT) AS expected_obs,
       dp.n_observations::DOUBLE /
         nullif(datediff('minute', dp.first_obs_ts, dp.last_obs_ts) / nullif(dp.nominal_interval_min, 0) + 1, 0) AS completeness
FROM dw.dim_deployment dp
JOIN dw.dim_station s USING (station_key)
JOIN dw.dim_instrument_type it USING (instrument_type_key);

-- -------------------------------------------------------------------------------------
-- SEED: static domains
-- -------------------------------------------------------------------------------------
INSERT OR REPLACE INTO dw.dim_instrument_type VALUES
 (1,'M','manual',NULL,'Water-level tape','Manual tape reading (suffix _M; wide sheets have no suffix)'),
 (2,'STAFF','manual',NULL,'Staff gauge','Surface-water staff gauge (A_Staff, B_staff, SW18_Staff)'),
 (3,'L','logger','Solinst (assumed)','Levelogger','Pressure transducer, suffix _L'),
 (4,'L2','logger','Solinst (assumed)','Levelogger (2nd unit)','Second logger at the same station, suffix _L2'),
 (5,'DVR','logger','Van Essen (assumed)','Diver','Pressure transducer, suffix _DVR'),
 (6,'INS','logger','In-Situ (assumed)','Level TROLL / Rugged TROLL','Pressure transducer, suffix _INS'),
 (7,'AQT','logger','In-Situ (assumed)','Aqua TROLL','Multiparameter sonde (level, temp, SpC), suffix _AQT'),
 (8,'AXM','logger',NULL,'(to confirm)','Multiparameter sonde with turbidity, suffix _AXM'),
 (9,'DEC','logger','METER/Decagon (assumed)','Soil moisture sensor','Suffix _DEC (STM52_DEC)'),
 (10,'TB','logger',NULL,'Tipping-bucket rain gauge','0.01 in per tip (RGnn)'),
 (11,'SOL','logger',NULL,'(to confirm)','Rain gauge variant, suffix _SOL'),
 (12,'THERM','manual',NULL,'Soil thermometer','RD_ST soil temperature'),
 (13,'STM','logger',NULL,'Soil moisture station','STMnn without suffix');

INSERT OR REPLACE INTO dw.dim_read_status VALUES
 (1,'READ_VALUE','(numeric value)',TRUE,TRUE,'MEASURED'),
 (2,'READ_DRY','Read - dry',TRUE,FALSE,'BELOW_WELL_BOTTOM'),
 (3,'READ_MUDDY','Read - muddy',TRUE,FALSE,'AT_WELL_BOTTOM'),
 (4,'READ_WET_TIP','Read - wet tip',TRUE,FALSE,'AT_WELL_BOTTOM'),
 (5,'READ_FROZEN','Read - frozen',TRUE,FALSE,'UNKNOWN'),
 (6,'READ_OTHER','Read - other',TRUE,FALSE,'UNKNOWN'),
 (7,'READ_ERROR','Read - error',TRUE,FALSE,'UNKNOWN'),
 (8,'NOT_READ_FLOODED','Not read - flooded',FALSE,FALSE,'UNKNOWN'),
 (9,'NOT_READ_INACCESSIBLE','Not read - inaccessible',FALSE,FALSE,'UNKNOWN'),
 (10,'NOT_READ_DAMAGED','Not read - damaged',FALSE,FALSE,'UNKNOWN'),
 (11,'NOT_READ_NOT_FOUND','Not read - not found',FALSE,FALSE,'UNKNOWN'),
 (12,'NOT_READ_REMOVED','Not read - removed',FALSE,FALSE,'UNKNOWN'),
 (13,'NOT_READ_DISCONTINUED','Not read - discontinued',FALSE,FALSE,'UNKNOWN'),
 (14,'NOT_READ_FROZEN','Not read - frozen',FALSE,FALSE,'UNKNOWN'),
 (15,'NOT_READ_OTHER','Not read - other',FALSE,FALSE,'UNKNOWN'),
 (16,'INVALID','(invalid)',FALSE,FALSE,'UNKNOWN');

INSERT OR REPLACE INTO dw.dim_parameter VALUES
 (1,'WATER_TEMP','Water temperature','°C','T / Temperature (water-level loggers)'),
 (2,'SPC','Specific conductance','µS/cm','Spc'),
 (3,'TDS','Total dissolved solids','mg/L','TDS'),
 (4,'TURB','Turbidity','NTU','TRB'),
 (5,'DO','Dissolved oxygen','mg/L','DO'),
 (6,'DO_PCT','Dissolved oxygen saturation','%','DOS'),
 (7,'ORP','Oxidation-reduction potential','mV','ORP'),
 (8,'PH','pH','pH units','PH'),
 (9,'VWC','Volumetric water content','m3/m3','Level1..Level5 (STMl)'),
 (10,'SOIL_TEMP','Soil temperature','°C','Temperature (STMl)'),
 (11,'BARO','Barometric pressure','m H2O','Baro / Level (RD_BARl)'),
 (12,'AIR_TEMP','Air temperature (baro logger)','°C','T / Temperature (RD_BARl)');

INSERT OR REPLACE INTO dw.dim_sensor_position VALUES (0,0,NULL),(1,1,NULL),(2,2,NULL),(3,3,NULL),(4,4,NULL),(5,5,NULL);

INSERT OR REPLACE INTO dw.dim_qa_flag (qa_flag_key, note_text, category, threshold_m, value_excluded, hydro_interpretation, reviewed)
VALUES (0, '', 'NONE', NULL, FALSE, 'MEASURED', TRUE);

INSERT OR REPLACE INTO dw.dim_hydrology_criterion VALUES
 (1,'SAT30_5PCT',0.30,5.0,NULL,'Saturation within 30 cm for >= 5% of growing season (to confirm)'),
 (2,'SAT30_12_5PCT',0.30,12.5,NULL,'Saturation within 30 cm for >= 12.5% of growing season (to confirm)'),
 (3,'SAT30_14D',0.30,NULL,14,'Saturation within 30 cm for >= 14 consecutive days (Regional Supplement; to confirm)');

INSERT OR REPLACE INTO audit.reconciliation_rule VALUES
 ('R-01','Version precedence','Within a project, files rank by variant (standard before archive/baro_variant), then workbook_modified desc, then query_window_end desc. For each observation key the row from the best-ranked file is kept; all versions stay in raw.* and differing ones are written to audit.value_conflict.','all facts'),
 ('R-02','Code normalisation','Station code = raw code with instrument suffix (_M,_L,_L2,_DVR,_INS,_AQT,_AXM,_DEC,_SOL,_staff) removed, spaces removed, upper-cased, single-digit sequence after a 2-digit prefix zero-padded (11-1VS -> 11-01VS), ST_ prefix removed for soil temperature. Mapping stored in dw.station_code_alias.','dim_station'),
 ('R-03','Derived elevations','Logger WLE = WL + sensor_reference_elev_m (sensor_offset_history); DTW = ground_surface_elev_m - WLE (station_elevation_history). Histories are derived from the preferred export rows (constant runs of WLE-WL and WLE+DTW) until survey data replaces them.','fact_logger_water_level'),
 ('R-04','Wide-to-long manual sheets','Older wide sheets (DT, ISGS_Num, one column per station) are unpivoted; a non-numeric cell is the read status. Newer long sheets map Code/Date/Time/LevelX/Status/Note directly. WLE and DTW sheets are joined on project, station, date.','fact_manual_water_reading'),
 ('R-05','Excel type repair','ISGS_Num stored as a date (e.g. 1900-04-08) is converted back to its serial (99; Excel 1900 leap-year bug handled for serials < 61). Dates stored as serial numbers (43074.0) are converted with epoch 1899-12-30.','all'),
 ('R-06','QA notes','Logger Note text maps to dim_qa_flag (category, threshold, interpretation). Rows whose values were blanked by a DRY note are kept and interpreted as censored "below sensor" observations, not missing data.','fact_logger_water_level, fact_sensor_reading'),
 ('R-07','Precipitation','Daily precipitation is computed from tips where tips exist, otherwise taken from PPTl-Da. Monthly and yearly sheets are not loaded (recomputed in marts) but are used as a load-time check. Days > 6 in are flagged is_suspect.','fact_precip_daily'),
 ('R-08','Baro-compensation variants','Project 77 MY2017 alternate files (EC25Baro, SwanRdBaro, 14VS only_EC25baro) are loaded with dim_deployment.baro_compensation set accordingly and never selected as the preferred version.','fact_logger_water_level'),
 ('R-09','Same-file duplicates','When one file has two rows for the same station/timestamp (overlapping deployments), the row with the later download (Visit Date) is kept; the other goes to audit.value_conflict.','fact_logger_water_level'),
 ('R-10','Out-of-scope sheets','Empty Sheet1/Sheet2/Sheet3, "(No Data from any query)", and the one-off Correlation/RawData analysis sheets (Project 53, MY2022) are not loaded.','raw');
