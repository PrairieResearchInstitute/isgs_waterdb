import { and, eq, sql, type SQL } from 'drizzle-orm';
import { alias, type AnyPgColumn } from 'drizzle-orm/pg-core';
import { stations } from './schema';

/**
 * `stations` is a type 2 slowly changing dimension: every version of a station shares the
 * durable key (site_id, code), and the current version has valid_to = 'infinity'.
 */

/**
 * Elevation reading columns. They are not edited through the station form, so a new version
 * created by an edit carries them over from the version it supersedes.
 */
export const readingColumns = {
	soLevel: stations.soLevel,
	soStatusId: stations.soStatusId,
	soNote: stations.soNote,
	mpeLevel: stations.mpeLevel,
	mpeStatusId: stations.mpeStatusId,
	mpeNote: stations.mpeNote,
	mpoLevel: stations.mpoLevel,
	mpoStatusId: stations.mpoStatusId,
	mpoNote: stations.mpoNote,
	wlLevel: stations.wlLevel,
	wlStatusId: stations.wlStatusId,
	wlNote: stations.wlNote,
	wlTimeOfWl: stations.wlTimeOfWl,
	lseLevel: stations.lseLevel,
	lseStatusId: stations.lseStatusId,
	lseNote: stations.lseNote
};

/** Filter for the currently valid version of a station row. */
export function isCurrent(table: { validTo: AnyPgColumn } = stations): SQL {
	return sql`${table.validTo} = 'infinity'`;
}

/** The specific station version a station visit was recorded against. */
export const stationVersion = alias(stations, 'station_version');

/**
 * Join condition from a station version row to the latest version of the same station
 * (selected as `stations`). That is the current version, or the last version if the
 * station has been retired.
 */
export function latestVersionOf(version: typeof stationVersion): SQL {
	return and(
		eq(stations.siteId, version.siteId),
		eq(stations.code, version.code),
		sql`${stations.validTo} = (
			SELECT max(s2.valid_to) FROM stations s2
			WHERE s2.site_id = ${version.siteId} AND s2.code = ${version.code}
		)`
	)!;
}
