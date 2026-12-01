from datetime import datetime

import pytest

from isgs_dagster import baro
from isgs_dagster.baro import DepthReading, compensate_depths, read_baro_csv
from isgs_dagster.level import read_level_csv, read_level_file
from tests.test_baro import BARO_SNIPPET, utc_ms

# Mirrors data/BaroMerge/INS_98_A_SW_20260225_RAW.csv: a Level TROLL 400 export
# with the "Level Reference Settings" preamble and a five-column data section.
LEVEL_RAW_SNIPPET = """\
Report Date:,11/30/2026 1:53:51 PM

Device Properties
Device,Level TROLL 400
Site,98 Kaskaskia
Serial Number,898708

Log Configuration
,Log Name,INS_98_A_SW
,Log Setup Time Zone,Unknown

Level Reference Settings At Log Creation
,        Level Measurement Mode,Depth
,              Specific Gravity,0.999

Other Log Settings
,Depth of Probe:,10.3106 (m)

Log Notes:
Date and Time,Note
12/4/2025 12:03:24 PM ,Used Battery: 20% Used Memory: 40%   User Name: toughpad.admin

Log Data:
Record Count,2

Time Zone: Central Standard Time

,,Sensor: Pres(A) 35.8ft                  ,Sensor: Pres(A) 35.8ft                  ,Sensor: Pres(A) 35.8ft                  ,
,Elapsed Time,SN#: 898708                             ,SN#: 898708                             ,SN#: 898708                             ,
Date and Time,Seconds     ,Temperature (C)                         ,Pressure (PSI)                          ,Depth (m)                               ,
12/4/2025 1:00:00 PM  ,       0.000,                                   0.477,                                  14.647,                                  10.308,
12/4/2025 2:00:00 PM  ,    3600.001,                                   1.900,                                  14.637,                                  10.301,
"""

# Mirrors ..._BAROMERGED.csv: WinSitu's baro-merged export adds a "Corrected"
# qualifier row and a Barometric Pressure column.
LEVEL_MERGED_SNIPPET = """\
Device Properties
Device,Level TROLL 400
Serial Number,898708

Level Reference Settings At Log Creation
,              Specific Gravity,0.999

Log Data:
Record Count,1

Time Zone: Central Standard Time

,,Sensor: Pres(A) 35.8ft                  ,Sensor: Pres(A) 35.8ft                  ,Sensor: Pres(A) 35.8ft                  ,Sensor: Baro-Adj Calc                   ,
,Elapsed Time,                                        ,Corrected                               ,Corrected                               ,                                        ,                                        ,
Date and Time,Seconds     ,Temperature (C)                         ,Pressure (PSI)                          ,Depth (m)                               ,Barometric Pressure (PSI)               ,
12/4/2025 2:00:00 PM  ,       0.000,                                   1.900,                                  -0.020,                                  -0.014,                                  14.657,
"""


def test_reads_raw_level_export():
    log = read_level_csv(LEVEL_RAW_SNIPPET)
    assert (log.device, log.site, log.serial_number) == ("Level TROLL 400", "98 Kaskaskia", "898708")
    assert log.time_zone == "Central Standard Time"
    assert log.specific_gravity == 0.999
    assert len(log.readings) == 2
    first = log.readings[0]
    assert first.timestamp == datetime(2025, 12, 4, 13, 0)
    assert first.utc_ms == utc_ms(2025, 12, 4, 19)  # CST is UTC-6
    assert (first.temperature_c, first.pressure_psi, first.depth_m) == (0.477, 14.647, 10.308)
    assert first.barometric_pressure_psi is None


def test_reads_baro_merged_export():
    log = read_level_csv(LEVEL_MERGED_SNIPPET)
    (reading,) = log.readings
    assert reading.pressure_psi == -0.020
    assert reading.depth_m == -0.014
    assert reading.barometric_pressure_psi == 14.657
    assert log.specific_gravity == 0.999


def test_depth_readings_feed_compensation():
    log = read_level_csv(LEVEL_RAW_SNIPPET)
    assert log.depth_readings()[1] == DepthReading(
        utc_ms=utc_ms(2025, 12, 4, 20), depth_m=10.301, temperature_c=1.9
    )


def test_read_level_file_handles_crlf_latin1(tmp_path):
    path = tmp_path / "level.csv"
    path.write_bytes(LEVEL_RAW_SNIPPET.replace("\n", "\r\n").encode("latin-1"))
    assert read_level_file(path) == read_level_csv(LEVEL_RAW_SNIPPET)


def test_level_export_without_depth_column_raises():
    with pytest.raises(ValueError, match="Depth"):
        read_level_csv(LEVEL_RAW_SNIPPET.replace("Depth (m)", "Level (ft)"))


@pytest.fixture
def calls(monkeypatch):
    """Replace the scientists' compensate_depth with a recorder returning -1."""
    recorded: list[tuple] = []

    def fake(depth_m, logger_temperature_c, baro_pressure_psi, baro_temperature_c):
        recorded.append((depth_m, logger_temperature_c, baro_pressure_psi, baro_temperature_c))
        return -1.0

    monkeypatch.setattr(baro, "compensate_depth", fake)
    return recorded


def test_compensate_depths_passes_baro_values_at_reading_time(calls):
    # BARO_SNIPPET: 16:00Z 14.409 PSI / 36.922 °C, 17:00Z 14.406 PSI / 36.443 °C.
    baro_log = read_baro_csv(BARO_SNIPPET)
    (result,) = compensate_depths(
        baro_log, [DepthReading(utc_ms=utc_ms(2025, 7, 2, 17), depth_m=10.0, temperature_c=5.0)]
    )
    assert calls == [(10.0, 5.0, pytest.approx(14.406), pytest.approx(36.443))]
    assert result.compensated_depth_m == -1.0
    assert result.baro_pressure_psi == pytest.approx(14.406)
    assert result.baro_temperature_c == pytest.approx(36.443)


def test_compensate_depths_interpolates_between_baro_readings(calls):
    baro_log = read_baro_csv(BARO_SNIPPET)
    compensate_depths(
        baro_log, [DepthReading(utc_ms=utc_ms(2025, 7, 2, 16, 30), depth_m=1.0, temperature_c=None)]
    )
    (_, _, pressure, temperature) = calls[0]
    assert 14.406 < pressure < 14.409
    assert 36.443 < temperature < 36.922


def test_compensate_depths_passes_none_without_baro_temperature(calls):
    # 18:00Z has a baro pressure but is past the last baro temperature.
    baro_log = read_baro_csv(BARO_SNIPPET)
    compensate_depths(
        baro_log, [DepthReading(utc_ms=utc_ms(2025, 7, 2, 18), depth_m=1.0, temperature_c=None)]
    )
    assert calls == [(1.0, None, pytest.approx(14.408), None)]


def test_compensate_depths_skips_readings_outside_baro_range(calls):
    baro_log = read_baro_csv(BARO_SNIPPET)
    (result,) = compensate_depths(
        baro_log, [DepthReading(utc_ms=utc_ms(2025, 7, 2, 15), depth_m=1.0, temperature_c=2.0)]
    )
    assert calls == []
    assert result.baro_pressure_psi is None
    assert result.compensated_depth_m is None
    assert result.depth_m == 1.0


def test_compensate_depths_skips_missing_depth(calls):
    baro_log = read_baro_csv(BARO_SNIPPET)
    (result,) = compensate_depths(
        baro_log, [DepthReading(utc_ms=utc_ms(2025, 7, 2, 17), depth_m=None, temperature_c=2.0)]
    )
    assert calls == []
    assert result.compensated_depth_m is None
    assert result.baro_pressure_psi == pytest.approx(14.406)
