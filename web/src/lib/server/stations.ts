import { and, eq, sql, type SQL } from 'drizzle-orm';
import { alias, type AnyPgColumn } from 'drizzle-orm/pg-core';
import { stations, type NewStation } from './schema';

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
 * The instant a 'YYYY-MM-DD' date column marks: UTC midnight, the same instant the seed uses
 * for a reading's valid_from.
 */
export function utcMidnightOf(date: AnyPgColumn): SQL<string> {
	return sql<string>`(${date}::date::timestamp AT TIME ZONE 'UTC')`;
}

export type Readings = Pick<NewStation, ReadingKey>;

/**
 * Elevation readings posted by a form whose field names are the reading keys (`soLevel`,
 * `soStatusId`, `soNote`, …, `wlTimeOfWl`). Blank fields become null.
 */
export function parseReadings(data: FormData): Readings {
	const text = (key: ReadingKey) => ((data.get(key) as string | null) ?? '').trim() || null;
	const level = (key: ReadingKey) => {
		const raw = text(key);
		const n = raw == null ? NaN : Number(raw);
		return Number.isFinite(n) ? n : null;
	};
	const statusId = (key: ReadingKey) => {
		const n = parseInt(text(key) ?? '');
		return isNaN(n) ? null : n;
	};
	return {
		soLevel: level('soLevel'),
		soStatusId: statusId('soStatusId'),
		soNote: text('soNote'),
		mpeLevel: level('mpeLevel'),
		mpeStatusId: statusId('mpeStatusId'),
		mpeNote: text('mpeNote'),
		mpoLevel: level('mpoLevel'),
		mpoStatusId: statusId('mpoStatusId'),
		mpoNote: text('mpoNote'),
		wlLevel: level('wlLevel'),
		wlStatusId: statusId('wlStatusId'),
		wlNote: text('wlNote'),
		wlTimeOfWl: text('wlTimeOfWl'),
		lseLevel: level('lseLevel'),
		lseStatusId: statusId('lseStatusId'),
		lseNote: text('lseNote')
	};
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
	const at = utcMidnightOf(date);
	return and(
		eq(table.siteId, version.siteId),
		eq(table.code, version.code),
		sql`${table.validFrom} <= ${at}`,
		sql`${table.validTo} > ${at}`
	)!;
}
