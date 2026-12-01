import math
from datetime import datetime, timezone

import numpy as np
import pytest

from isgs_dagster.baro import BaroReading, read_baro_csv, read_baro_file


def utc_ms(*args: int) -> int:
    return int(datetime(*args, tzinfo=timezone.utc).timestamp() * 1000)

# Mirrors the structure of a real BaroTROLL 500 WinSitu export
# (INS_2_BAROLT_BARO_20260421.csv): the device/log preamble, a "Log Notes"
# section whose `Date and Time,Note` header must NOT be taken for the data
# header, the sensor qualifier rows, then space-padded data rows with a
# trailing comma (one with a blank temperature cell).
BARO_SNIPPET = """\
Report Date:,4/23/2026 7:30:38 AM
Report User Name:,erhill

Log File Properties
File Name,INS_2_BAROLT_BARO_2026-04-21_10-32-29-752.wsl
Create Date,4/21/2026 10:32:18 AM

Device Properties
Device,BaroTROLL 500
Site,IBSP
Device Name,
Serial Number,722054

Log Configuration
,Log Name,INS_2_BAROLT_BARO
,Create Date,7/2/2025 9:35:35 AM Central Standard Time

Log Notes:
Date and Time,Note
7/2/2025 9:35:40 AM   ,Used Battery: 28% Used Memory: 6%   User Name: toughpad.admin


Log Data:
Record Count,3

Sensors,1

 ,1,722054,Baro-Pressure/Temp

Time Zone: Central Standard Time

,,Sensor: Baro Pres                       ,Sensor: Baro Pres                       ,
,Elapsed Time,SN#: 722054                             ,SN#: 722054                             ,
Date and Time,Seconds     ,Temperature (C)                         ,Barometric Pressure (PSI)               ,
7/2/2025 10:00:00 AM  ,       0.000,                                  36.922,                                  14.409,
7/2/2025 11:00:00 AM  ,    3600.001,                                  36.443,                                  14.406,
7/2/2025 12:00:00 PM  ,    7200.001,                                        ,                                  14.408,

"""


def test_reads_readings():
    log = read_baro_csv(BARO_SNIPPET)
    assert log.readings[:2] == [
        BaroReading(datetime(2025, 7, 2, 10, 0, 0), utc_ms(2025, 7, 2, 16), 0.0, 36.922, 14.409),
        BaroReading(
            datetime(2025, 7, 2, 11, 0, 0), utc_ms(2025, 7, 2, 17), 3600.001, 36.443, 14.406
        ),
    ]
    assert len(log.readings) == 3


def test_utc_is_fixed_cst_offset_without_dst():
    # "Central Standard Time" is UTC-6 even in July, when Chicago is on CDT:
    # the logger clock does not observe daylight saving time.
    reading = read_baro_csv(BARO_SNIPPET).readings[0]
    assert reading.utc_ms == 1751472000000  # 2025-07-02T16:00:00Z


def test_spline_passes_through_readings():
    log = read_baro_csv(BARO_SNIPPET)
    for reading in log.readings:
        assert log.pressure_spline(reading.utc_ms) == pytest.approx(
            reading.barometric_pressure_psi
        )


def test_spline_interpolates_between_readings():
    log = read_baro_csv(BARO_SNIPPET)
    half_past_ten = float(log.pressure_spline(utc_ms(2025, 7, 2, 16, 30)))
    assert 14.406 < half_past_ten < 14.409


def test_spline_does_not_overshoot_between_readings():
    # Pressures 14.409, 14.406, 14.408: a plain cubic spline dips below 14.406
    # between 11:00 and noon local; PCHIP stays within the two readings.
    log = read_baro_csv(BARO_SNIPPET)
    between = np.linspace(utc_ms(2025, 7, 2, 17), utc_ms(2025, 7, 2, 18), 61)
    values = log.pressure_spline(between)
    assert values.min() >= 14.406 - 1e-12
    assert values.max() <= 14.408 + 1e-12


def test_spline_does_not_extrapolate():
    log = read_baro_csv(BARO_SNIPPET)
    first, last = log.readings[0].utc_ms, log.readings[-1].utc_ms
    assert math.isnan(log.pressure_spline(first - 1))
    assert math.isnan(log.pressure_spline(last + 1))


def test_spline_skips_blank_pressure():
    blank = BARO_SNIPPET.replace(
        "36.443,                                  14.406,", "36.443,                                        ,"
    )
    log = read_baro_csv(blank)
    assert log.readings[1].barometric_pressure_psi is None
    # Fitted through the two remaining points, so 11:00 lies on their line.
    assert float(log.pressure_spline(utc_ms(2025, 7, 2, 17))) == pytest.approx(14.4085)


def test_temperature_spline_passes_through_readings():
    log = read_baro_csv(BARO_SNIPPET)
    with_temperature = [r for r in log.readings if r.temperature_c is not None]
    assert len(with_temperature) == 2  # the third row's temperature is blank
    for reading in with_temperature:
        assert log.temperature_spline(reading.utc_ms) == pytest.approx(reading.temperature_c)


def test_temperature_spline_interpolates_between_readings():
    log = read_baro_csv(BARO_SNIPPET)
    half_past_ten = float(log.temperature_spline(utc_ms(2025, 7, 2, 16, 30)))
    assert 36.443 < half_past_ten < 36.922


def test_temperature_spline_does_not_extrapolate():
    log = read_baro_csv(BARO_SNIPPET)
    assert math.isnan(log.temperature_spline(utc_ms(2025, 7, 2, 15, 59)))
    # Noon local has a pressure but no temperature, so it is past the
    # temperature spline's range even though the pressure spline covers it.
    assert math.isnan(log.temperature_spline(utc_ms(2025, 7, 2, 18)))
    assert not math.isnan(log.pressure_spline(utc_ms(2025, 7, 2, 18)))


def test_single_temperature_gives_no_spline():
    one_temperature = BARO_SNIPPET.replace(
        "36.443,                                  14.406,", ",                                  14.406,"
    )
    log = read_baro_csv(one_temperature)
    assert log.temperature_spline is None
    assert log.pressure_spline is not None


def test_missing_temperature_column_gives_no_spline():
    no_temperature = BARO_SNIPPET.replace("Temperature (C)", "Conductivity (uS/cm)")
    log = read_baro_csv(no_temperature)
    assert all(r.temperature_c is None for r in log.readings)
    assert log.temperature_spline is None


def test_fewer_than_two_pressures_raises():
    one_row = BARO_SNIPPET.split("7/2/2025 11:00:00 AM")[0]
    with pytest.raises(ValueError, match="at least 2"):
        read_baro_csv(one_row)


def test_repeated_timestamp_raises():
    repeated = BARO_SNIPPET.replace("7/2/2025 12:00:00 PM", "7/2/2025 11:00:00 AM")
    with pytest.raises(ValueError, match="strictly increasing"):
        read_baro_csv(repeated)


def test_unknown_time_zone_raises():
    unknown = BARO_SNIPPET.replace("Central Standard Time", "Central Daylight Time")
    with pytest.raises(ValueError, match="Unrecognised WinSitu CSV time zone"):
        read_baro_csv(unknown)


def test_missing_time_zone_raises():
    no_zone = BARO_SNIPPET.replace("Time Zone: Central Standard Time", "")
    with pytest.raises(ValueError, match="no `Time Zone:` line"):
        read_baro_csv(no_zone)


def test_reads_log_metadata():
    log = read_baro_csv(BARO_SNIPPET)
    assert log.device == "BaroTROLL 500"
    assert log.site == "IBSP"
    assert log.serial_number == "722054"
    assert log.time_zone == "Central Standard Time"
    assert log.record_count == 3


def test_blank_cell_is_none():
    reading = read_baro_csv(BARO_SNIPPET).readings[2]
    assert reading.timestamp == datetime(2025, 7, 2, 12, 0, 0)
    assert reading.temperature_c is None
    assert reading.barometric_pressure_psi == 14.408


def test_ignores_log_notes_header():
    timestamps = [r.timestamp for r in read_baro_csv(BARO_SNIPPET).readings]
    assert datetime(2025, 7, 2, 9, 35, 40) not in timestamps


def test_handles_crlf():
    crlf = BARO_SNIPPET.replace("\n", "\r\n")
    assert read_baro_csv(crlf) == read_baro_csv(BARO_SNIPPET)


def test_locates_columns_by_name():
    swapped = BARO_SNIPPET.replace(
        "Date and Time,Seconds     ,Temperature (C)                         ,Barometric Pressure (PSI)               ,",
        "Date and Time,Seconds     ,Barometric Pressure (PSI)               ,Temperature (C)                         ,",
    )
    first = read_baro_csv(swapped).readings[0]
    assert first.barometric_pressure_psi == 36.922
    assert first.temperature_c == 14.409


def test_missing_data_header_raises():
    preamble_only = BARO_SNIPPET.split("Date and Time,Seconds")[0]
    with pytest.raises(ValueError, match="no `Date and Time,Seconds"):
        read_baro_csv(preamble_only)


def test_read_baro_file_decodes_latin1(tmp_path):
    # WinSitu exports are not UTF-8; a degree sign is a single 0xB0 byte.
    with_degree = BARO_SNIPPET.replace("Site,IBSP", "Site,IBSP 20°C")
    path = tmp_path / "baro.csv"
    path.write_bytes(with_degree.replace("\n", "\r\n").encode("latin-1"))
    log = read_baro_file(path)
    assert log.site == "IBSP 20°C"
    assert log.readings == read_baro_csv(BARO_SNIPPET).readings


def test_missing_pressure_column_raises():
    no_pressure = BARO_SNIPPET.replace("Barometric Pressure (PSI)", "Level (ft)")
    with pytest.raises(ValueError, match="Barometric Pressure"):
        read_baro_csv(no_pressure)
