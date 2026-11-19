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
type ReadingKey =
	| 'soLevel'
	| 'soStatusId'
	| 'soNote'
	| 'mpeLevel'
	| 'mpeStatusId'
	| 'mpeNote'
	| 'mpoLevel'
	| 'mpoStatusId'
	| 'mpoNote'
	| 'wlLevel'
	| 'wlStatusId'
	| 'wlNote'
	| 'wlTimeOfWl'
	| 'lseLevel'
	| 'lseStatusId'
	| 'lseNote';

/** The elevation reading columns of `stations` or an alias of it. */
export function readingColumnsOf<T extends Record<ReadingKey, AnyPgColumn>>(
	table: T
): Pick<T, ReadingKey> {
	return {
		soLevel: table.soLevel,
		soStatusId: table.soStatusId,
		soNote: table.soNote,
		mpeLevel: table.mpeLevel,
		mpeStatusId: table.mpeStatusId,
		mpeNote: table.mpeNote,
		mpoLevel: table.mpoLevel,
		mpoStatusId: table.mpoStatusId,
		mpoNote: table.mpoNote,
		wlLevel: table.wlLevel,
		wlStatusId: table.wlStatusId,
		wlNote: table.wlNote,
		wlTimeOfWl: table.wlTimeOfWl,
		lseLevel: table.lseLevel,
		lseStatusId: table.lseStatusId,
		lseNote: table.lseNote
	};
}

export const readingColumns = readingColumnsOf(stations);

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

/**
 * Join condition from a station version row to the version of the same station that was
 * valid on `date` (a 'YYYY-MM-DD' column, read as UTC midnight, the same instant the seed
 * uses for a reading's valid_from). A reading taken on that date is therefore included.
 */
export function versionValidOn(
	table: Record<'siteId' | 'code' | 'validFrom' | 'validTo', AnyPgColumn>,
	version: typeof stationVersion,
	date: AnyPgColumn
): SQL {
	const at = sql`(${date}::date::timestamp AT TIME ZONE 'UTC')`;
	return and(
		eq(table.siteId, version.siteId),
		eq(table.code, version.code),
		sql`${table.validFrom} <= ${at}`,
		sql`${table.validTo} > ${at}`
	)!;
}
