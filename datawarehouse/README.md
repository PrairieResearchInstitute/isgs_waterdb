# Wetlands Monitoring Data Warehouse — Dimensional Model

> **Status: DRAFT.** This is a working draft. A new version is in progress, so table names, rules and diagrams may change.

A dimensional data warehouse for the ISGS wetland monitoring data held in the `Graph_Project_NNN.xlsx` workbooks (30 projects, 2011–2026). Target platform: **DuckDB**.

## What the model covers

| Business process | Fact table | Grain |
|---|---|---|
| Manual water-level readings (wells, staff gauges) | `fact_manual_water_reading` | station × reading date |
| Logger water levels | `fact_logger_water_level` | station × instrument × timestamp |
| Other sensor series (water quality, soil moisture, barometric pressure) | `fact_sensor_reading` | station × instrument × timestamp × parameter × probe position |
| Rain-gauge tips | `fact_precip_tip` | rain gauge × tip timestamp |
| Daily precipitation | `fact_precip_daily` | rain gauge × day |
| Manual soil temperature | `fact_soil_temperature_manual` | station × date |
| Site visits | `fact_site_visit` | project × visit date |

**Conformed dimensions** (shared across facts): `dim_date` (with a Sep 1–Aug 31 monitoring year), `dim_project`, `dim_station`, `dim_instrument_type`, `dim_deployment`, `dim_source_file`.

**Other dimensions:** `dim_site`, `dim_visit`, `dim_read_status`, `dim_qa_flag` (junk dimension of logger QA notes), `dim_parameter`, `dim_sensor_position`, `dim_crew_member`, `dim_hydrology_criterion`.

**Supporting tables:** `bridge_visit_crew` (visit ↔ crew), `station_code_alias` (raw station codes → stations), `growing_season` (per project and year).

**Elevation history (Type 2, joined by date/time range):** `station_elevation_history` (ground-surface elevation) and `sensor_offset_history` (logger reference elevation). Logger facts store the raw water level (WL); water-level elevation and depth to water are derived in views from these histories.

**Database layers:** `raw` (all source rows and versions) → `stg` (normalised) → `dw` (dimensions and facts) → `mart` (views for hydrographs, daily hydrology, growing-season hydroperiod, precipitation roll-ups, deployment QA), plus `audit` (lineage, version conflicts, anomalies, rules).

## Files

| Path | Contents |
|---|---|
| `schema.sql` | DuckDB DDL for all schemas, tables, views and seed values |

## Diagrams

All diagrams describe the `dw` schema in `schema.sql`.

| File | Description |
|---|---|
| `wetlands_dw_model.drawio` | Editable entity-relationship diagram of all 26 tables with every column and PK/FK markers. Open in draw.io, or in Miro via the Draw.io Diagrams app. |
| `wetlands_dw_model.png` | The same diagram as an image. |
| `wetlands_dw_model.mmd` | Mermaid `erDiagram` of the same tables with all 57 relationships labelled by FK column (auto-laid out). |

Layout of the draw.io/image version, top to bottom: elevation histories and supporting tables → conformed dimensions → fact tables → process-specific dimensions → crew bridge. Colours: blue = facts, yellow = conformed dimensions, green = dimensions, grey = elevation histories, purple = bridge/alias/configuration.

For readability it draws 34 of the 57 relationships. Lines from facts to `dim_date`, `dim_project` and `dim_source_file`, lines to `dim_source_file` elsewhere, and `dim_visit` → `dim_project` are omitted; the FK columns remain listed in each table. The Mermaid version shows every relationship.
