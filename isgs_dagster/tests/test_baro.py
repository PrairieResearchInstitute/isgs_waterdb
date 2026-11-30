from datetime import datetime

import pytest

from isgs_dagster.baro import BaroReading, read_baro_csv, read_baro_file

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
        BaroReading(datetime(2025, 7, 2, 10, 0, 0), 0.0, 36.922, 14.409),
        BaroReading(datetime(2025, 7, 2, 11, 0, 0), 3600.001, 36.443, 14.406),
    ]
    assert len(log.readings) == 3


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
