from urllib.parse import urlparse

import dagster as dg

from isgs_dagster.baro import WINSITU_ENCODING, read_baro_csv
from isgs_dagster.resources import ObjectStoreResource


class BaroCorrectedLevelsConfig(dg.Config):
    station_visit_id: int = 3036
    uri: str  = "s3://watershed/station-visits/3036/1796064551060-INS_2_BAROLT_BARO_20260421.csv"


@dg.asset(name="BaroCorrectedLevels")
def baro_corrected_levels(
    context: dg.AssetExecutionContext,
    config: BaroCorrectedLevelsConfig,
    rustfs: ObjectStoreResource,
) -> dg.MaterializeResult:
    parsed = urlparse(config.uri)
    response = rustfs.get_s3_client().get_object(
        Bucket=parsed.netloc, Key=parsed.path.lstrip("/")
    )
    baro_log = read_baro_csv(response["Body"].read().decode(WINSITU_ENCODING))

    if baro_log.record_count is not None and baro_log.record_count != len(baro_log.readings):
        context.log.warning(
            f"{config.uri} declares {baro_log.record_count} records "
            f"but {len(baro_log.readings)} were read"
        )

    if baro_log.temperature_spline is None:
        context.log.warning(f"{config.uri} has too few temperature readings for a spline")

    # TODO: read this visit's `pressure_temperature_depth` rows, convert each
    # naive timestamp to UTC epoch ms (`isgs_dagster.winsitu.to_utc_ms`, with the
    # level logger's time zone), build `isgs_dagster.baro.DepthReading`s, run
    # `compensate_depths(baro_log, readings)` and write `compensated_depth_m`
    # back. The algorithm itself is `isgs_dagster.baro.compensate_depth`.
    context.log.info(
        f"Read {len(baro_log.readings)} baro readings for "
        f"station_visit_id={config.station_visit_id}"
    )

    metadata: dict[str, dg.RawMetadataValue] = {
        "station_visit_id": config.station_visit_id,
        "uri": config.uri,
        "readings": len(baro_log.readings),
        "device": baro_log.device or "",
        "serial_number": baro_log.serial_number or "",
        "time_zone": baro_log.time_zone or "",
    }
    if baro_log.readings:
        metadata["first_reading"] = baro_log.readings[0].timestamp.isoformat()
        metadata["last_reading"] = baro_log.readings[-1].timestamp.isoformat()
    temperatures = [r.temperature_c for r in baro_log.readings if r.temperature_c is not None]
    if temperatures:
        metadata["temperature_min_c"] = min(temperatures)
        metadata["temperature_max_c"] = max(temperatures)
    return dg.MaterializeResult(metadata=metadata)
