import { readFileSync } from 'fs';
import { resolve } from 'path';
import postgres from 'postgres';
import { drizzle } from 'drizzle-orm/postgres-js';
import { sql } from 'drizzle-orm';
import * as schema from '../src/lib/server/schema.js';

const connectionString = process.env.DATABASE_URL;
if (!connectionString) throw new Error('DATABASE_URL is not set');

const client = postgres(connectionString);
const db = drizzle(client, { schema });

function parseNdjson<T>(filePath: string): T[] {
	return readFileSync(filePath, 'utf-8')
		.split('\n')
		.filter((l) => l.trim())
		.map((l) => JSON.parse(l) as T);
}

function chunkArray<T>(arr: T[], size: number): T[][] {
	const chunks: T[][] = [];
	for (let i = 0; i < arr.length; i += size) chunks.push(arr.slice(i, i + size));
	return chunks;
}

function parseDate(raw: string | undefined | null): string | null {
	if (!raw) return null;
	// Format: "MM/DD/YY HH:MM:SS" or "MM/DD/YYYY HH:MM:SS"
	const match = raw.match(/^(\d{1,2})\/(\d{1,2})\/(\d{2,4})/);
	if (!match) return null;
	const [, mm, dd, yy] = match;
	const year = yy.length === 2 ? (parseInt(yy) < 50 ? `20${yy}` : `19${yy}`) : yy;
	return `${year}-${mm.padStart(2, '0')}-${dd.padStart(2, '0')}`;
}

function parseTime(raw: string | undefined | null): string | null {
	if (!raw) return null;
	// Access stores time-only values on the 12/30/1899 epoch: "12/30/99 HH:MM:SS".
	const match = raw.match(/(\d{1,2}):(\d{2})(?::(\d{2}))?$/);
	if (!match) return null;
	const [, hh, mm, ss] = match;
	return `${hh.padStart(2, '0')}:${mm}:${ss ?? '00'}`;
}

// One row of data/Elevation_Reads.json (see scripts/export_elevation_reads.py): the SO, MPE,
// MPO, WL and LSE read tables joined on (VisitID, StationID).
type ReadPrefix = 'SO' | 'MPE' | 'MPO' | 'WL' | 'LSE';
type RawElevationRead = { VisitID: number; StationID: number; WL_TimeOfWL: string | null } & Record<
	`${ReadPrefix}_Level` | `${ReadPrefix}_StatusID`,
	number | null
> &
	Record<`${ReadPrefix}_Note`, string | null>;

type Readings = Pick<
	typeof schema.stations.$inferInsert,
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
	| 'lseNote'
>;

function emptyReadings(): Readings {
	return {
		soLevel: null,
		soStatusId: null,
		soNote: null,
		mpeLevel: null,
		mpeStatusId: null,
		mpeNote: null,
		mpoLevel: null,
		mpoStatusId: null,
		mpoNote: null,
		wlLevel: null,
		wlStatusId: null,
		wlNote: null,
		wlTimeOfWl: null,
		lseLevel: null,
		lseStatusId: null,
		lseNote: null
	};
}

/**
 * Overlay one visit's readings onto the previous version's. Each read table is a group
 * (level, status, note, and for WL the time); a group the visit did not record (all null) is
 * carried forward unchanged.
 */
function applyRead(previous: Readings, r: RawElevationRead): Readings {
	const next = { ...previous };
	if (r.SO_Level != null || r.SO_StatusID != null || r.SO_Note != null) {
		Object.assign(next, { soLevel: r.SO_Level, soStatusId: r.SO_StatusID, soNote: r.SO_Note });
	}
	if (r.MPE_Level != null || r.MPE_StatusID != null || r.MPE_Note != null) {
		Object.assign(next, {
			mpeLevel: r.MPE_Level,
			mpeStatusId: r.MPE_StatusID,
			mpeNote: r.MPE_Note
		});
	}
	if (r.MPO_Level != null || r.MPO_StatusID != null || r.MPO_Note != null) {
		Object.assign(next, {
			mpoLevel: r.MPO_Level,
			mpoStatusId: r.MPO_StatusID,
			mpoNote: r.MPO_Note
		});
	}
	if (r.WL_Level != null || r.WL_StatusID != null || r.WL_Note != null || r.WL_TimeOfWL != null) {
		Object.assign(next, {
			wlLevel: r.WL_Level,
			wlStatusId: r.WL_StatusID,
			wlNote: r.WL_Note,
			wlTimeOfWl: parseTime(r.WL_TimeOfWL)
		});
	}
	if (r.LSE_Level != null || r.LSE_StatusID != null || r.LSE_Note != null) {
		Object.assign(next, {
			lseLevel: r.LSE_Level,
			lseStatusId: r.LSE_StatusID,
			lseNote: r.LSE_Note
		});
	}
	return next;
}

const dataDir = resolve(import.meta.dirname, '../../data');
// Fallback valid_from for a station version with no begin date or reading date.
const seededAt = new Date().toISOString();

async function main() {
	// Seed LUT_SiteType
	const siteTypeRows = parseNdjson<{ ID: number; SiteType: string }>(
		`${dataDir}/LUT_SiteType.json`
	);
	await db
		.insert(schema.lutSiteType)
		.values(siteTypeRows.map((r) => ({ id: r.ID, siteType: r.SiteType })))
		.onConflictDoNothing();
	console.log(`Seeded ${siteTypeRows.length} site types`);

	// Seed LUT_County_Names
	const countyRows = parseNdjson<{ CNTYCODE: number; CNTYNAME: string }>(
		`${dataDir}/LUT_County_Names.json`
	);
	await db
		.insert(schema.lutCountyNames)
		.values(countyRows.map((r) => ({ cntycode: r.CNTYCODE, cntyname: r.CNTYNAME })))
		.onConflictDoNothing();
	console.log(`Seeded ${countyRows.length} county names`);

	// Seed Projects
	type RawProject = {
		ID: number;
		ISGS_Num?: string;
		IDOT_Name?: string;
		ISGS_Name?: string;
		BeginDT?: string;
		EndDT?: string;
		FA_num?: string;
		County?: string;
		TypeID?: number;
		SeqCode?: string;
	};
	const projectRows = parseNdjson<RawProject>(`${dataDir}/Projects.json`);
	await db
		.insert(schema.sites)
		.values(
			projectRows.map((r) => ({
				id: r.ID,
				isgsNum: r.ISGS_Num ?? null,
				idotName: r.IDOT_Name ?? null,
				isgsName: r.ISGS_Name ?? r.IDOT_Name ?? `Site ${r.ID}`,
				beginDt: parseDate(r.BeginDT),
				endDt: parseDate(r.EndDT),
				faNum: r.FA_num ?? null,
				county: r.County ? parseInt(r.County) : null,
				typeId: r.TypeID ?? null,
				seqCode: r.SeqCode ?? null
			}))
		)
		.onConflictDoNothing();
	console.log(`Seeded ${projectRows.length} sites`);

	// Seed LUTC_Initials
	type RawInitials = { Initials: string; FirstName?: string; LastName?: string };
	const initialsRows = parseNdjson<RawInitials>(`${dataDir}/LUTC_Initials.json`);
	await db
		.insert(schema.lutcInitials)
		.values(
			initialsRows.map((r) => ({
				initials: r.Initials,
				firstName: r.FirstName ?? null,
				lastName: r.LastName ?? null
			}))
		)
		.onConflictDoNothing();
	console.log(`Seeded ${initialsRows.length} initials`);

	// Seed Visits
	type RawVisit = {
		ID: number;
		ProjectID: number;
		DT: string;
		By: string;
		Note?: string;
		ReviewedBy?: string;
		ReviewedDate?: string;
	};
	const visitRows = parseNdjson<RawVisit>(`${dataDir}/Visits.json`);

	// Ensure all initials referenced by visits exist in lutcInitials
	const referencedInitials = Array.from(
		new Set(visitRows.flatMap((r) => [r.By, ...(r.ReviewedBy ? [r.ReviewedBy] : [])]))
	);
	await db
		.insert(schema.lutcInitials)
		.values(referencedInitials.map((i) => ({ initials: i, firstName: null, lastName: null })))
		.onConflictDoNothing();
	await db
		.insert(schema.visits)
		.values(
			visitRows.map((r) => ({
				id: r.ID,
				siteId: r.ProjectID,
				dt: parseDate(r.DT),
				by: r.By,
				note: r.Note ?? null,
				reviewedBy: r.ReviewedBy ?? null,
				reviewedDate: parseDate(r.ReviewedDate)
			}))
		)
		.onConflictDoNothing();
	console.log(`Seeded ${visitRows.length} visits`);

	// Seed LUT_Station_Type
	type RawStationType = { ID: number; Type: string; ShortType?: string };
	const stationTypeRows = parseNdjson<RawStationType>(`${dataDir}/LUT_Station_Type.json`);
	await db
		.insert(schema.lutStationType)
		.values(
			stationTypeRows.map((r) => ({ id: r.ID, type: r.Type, shortType: r.ShortType ?? null }))
		)
		.onConflictDoNothing();
	console.log(`Seeded ${stationTypeRows.length} station types`);

	// Seed LUT_LocationType
	type RawLocationType = { ID: number; LocationType: string };
	const locationTypeRows = parseNdjson<RawLocationType>(`${dataDir}/LUT_LocationType.json`);
	await db
		.insert(schema.lutLocationType)
		.values(locationTypeRows.map((r) => ({ id: r.ID, locationType: r.LocationType })))
		.onConflictDoNothing();
	console.log(`Seeded ${locationTypeRows.length} location types`);

	// Seed LUT_Station_InstType
	type RawInstType = { ID: number; InstType: string; WLE_Equation?: string };
	const instTypeRows = parseNdjson<RawInstType>(`${dataDir}/LUT_Station_InstType.json`);
	await db
		.insert(schema.lutStationInstType)
		.values(
			instTypeRows.map((r) => ({
				id: r.ID,
				instType: r.InstType,
				wleEquation: r.WLE_Equation ?? null
			}))
		)
		.onConflictDoNothing();
	console.log(`Seeded ${instTypeRows.length} instrument types`);

	// Seed LUT_Station_Units
	type RawStationUnits = { ID: number; Units_Reading: string; Conv_Factor?: number };
	const stationUnitsRows = parseNdjson<RawStationUnits>(`${dataDir}/LUT_Station_Units.json`);
	await db
		.insert(schema.lutStationUnits)
		.values(
			stationUnitsRows.map((r) => ({
				id: r.ID,
				unitsReading: r.Units_Reading,
				convFactor: r.Conv_Factor ?? null
			}))
		)
		.onConflictDoNothing();
	console.log(`Seeded ${stationUnitsRows.length} station units`);

	// Seed LUT_Station_ReadType
	type RawReadType = {
		ID: number;
		LoggerType: string;
		ReadType: string;
		IDRT: number;
		LoggerTypeShort?: string;
		IsWQ: number;
		SortOrder?: number;
	};
	const readTypeRows = parseNdjson<RawReadType>(`${dataDir}/LUT_Station_ReadType.json`);
	await db
		.insert(schema.lutStationReadType)
		.values(
			readTypeRows.map((r) => ({
				id: r.ID,
				loggerType: r.LoggerType,
				readType: r.ReadType,
				idrt: r.IDRT,
				loggerTypeShort: r.LoggerTypeShort ?? null,
				isWQ: r.IsWQ,
				sortOrder: r.SortOrder ?? null
			}))
		)
		.onConflictDoNothing();
	console.log(`Seeded ${readTypeRows.length} read types`);

	// Seed LUT_Status
	type RawStatus = { ID: number; Status: string };
	const statusRows = parseNdjson<RawStatus>(`${dataDir}/LUT_Status.json`);
	await db
		.insert(schema.lutStatus)
		.values(statusRows.map((r) => ({ id: r.ID, status: r.Status })))
		.onConflictDoNothing();
	console.log(`Seeded ${statusRows.length} statuses`);

	// Seed LUT_BoringMethod
	type RawBoringMethod = { ID: number; BoringMethod: string };
	const boringMethodRows = parseNdjson<RawBoringMethod>(`${dataDir}/LUT_BoringMethod.json`);
	await db
		.insert(schema.lutBoringMethod)
		.values(boringMethodRows.map((r) => ({ id: r.ID, boringMethod: r.BoringMethod })))
		.onConflictDoNothing();
	console.log(`Seeded ${boringMethodRows.length} boring methods`);

	// Seed Stations
	type RawStation = {
		ID: number;
		ProjectID: number;
		TypeID: number;
		Code?: string;
		BeginDT?: string;
		EndDT?: string;
		StaName: string;
		LabelAlt?: string;
		Longitude?: number;
		Latitude?: number;
		LocationTypeID?: number;
		Initials: string;
		InstTypeID?: number;
		InstUnitsID?: number;
		StationTypeID?: number;
		ISGS_ID?: string;
		BorDT?: string;
		BorMethodID?: number;
		Comment?: string;
	};
	const stationRows = parseNdjson<RawStation>(`${dataDir}/Stations.json`);

	// Stations are a slowly changing dimension keyed by (site_id, code), so a code may be
	// used by only one current station per site. The source data reuses some codes at a site
	// for stations of different types: the lowest ID keeps the code, and later duplicates get
	// `${code}-${typeId}`. Missing codes fall back to the station ID.
	const stationCodes = new Map<number, string>();
	const usedCodes = new Set<string>();
	for (const r of [...stationRows].sort((a, b) => a.ID - b.ID)) {
		let code = r.Code?.trim() || String(r.ID);
		if (usedCodes.has(`${r.ProjectID}|${code}`)) {
			const renamed = `${code}-${r.TypeID}`;
			console.warn(
				`Station ${r.ID}: code "${code}" already used at site ${r.ProjectID}; using "${renamed}"`
			);
			code = renamed;
		}
		usedCodes.add(`${r.ProjectID}|${code}`);
		stationCodes.set(r.ID, code);
	}

	// Elevation readings, one row per (visit, station). Each reading becomes a station version.
	const readRows = parseNdjson<RawElevationRead>(`${dataDir}/Elevation_Reads.json`);
	const visitDateById = new Map(visitRows.map((r) => [r.ID, parseDate(r.DT)]));
	const readsByStation = new Map<number, (RawElevationRead & { date: string })[]>();
	for (const r of readRows) {
		const date = visitDateById.get(r.VisitID);
		if (!date) throw new Error(`Elevation read for visit ${r.VisitID} has no visit date`);
		const list = readsByStation.get(r.StationID) ?? [];
		list.push({ ...r, date });
		readsByStation.set(r.StationID, list);
	}
	for (const list of readsByStation.values()) {
		list.sort((a, b) => a.date.localeCompare(b.date) || a.VisitID - b.VisitID);
	}

	// Stations are a slowly changing dimension, so the reading history is the version history,
	// from earliest to latest. Version 1 keeps the legacy station ID and holds the station
	// attributes plus the first reading; each later reading adds a version (with a new ID after
	// the legacy IDs) valid from its visit date. Reading groups a visit did not record are
	// carried forward from the previous version.
	let nextVersionId = Math.max(...stationRows.map((r) => r.ID)) + 1;
	const versionIdByVisitStation = new Map<string, number>();
	const stationValues: (typeof schema.stations.$inferInsert)[] = [];
	for (const r of stationRows) {
		const attributes = {
			siteId: r.ProjectID,
			typeId: r.TypeID,
			code: stationCodes.get(r.ID)!,
			beginDt: parseDate(r.BeginDT),
			endDt: parseDate(r.EndDT),
			staName: r.StaName,
			labelAlt: r.LabelAlt ?? null,
			longitude: r.Longitude ?? null,
			latitude: r.Latitude ?? null,
			locationTypeId: r.LocationTypeID ?? null,
			initials: r.Initials,
			instTypeId: r.InstTypeID ?? null,
			instUnitsId: r.InstUnitsID ?? null,
			stationTypeId: r.StationTypeID ?? null,
			isgsId: r.ISGS_ID ?? null,
			borDt: parseDate(r.BorDT),
			borMethodId: r.BorMethodID ?? null,
			comment: r.Comment ?? null
		};
		const beginDt = attributes.beginDt;
		const reads = readsByStation.get(r.ID) ?? [];

		if (reads.length === 0) {
			stationValues.push({
				id: r.ID,
				...attributes,
				...emptyReadings(),
				validFrom: beginDt ?? seededAt,
				validTo: 'infinity'
			});
			continue;
		}

		const versions: (typeof schema.stations.$inferInsert)[] = [];
		let readings = emptyReadings();
		reads.forEach((read, i) => {
			if (i > 0 && read.date === reads[i - 1].date) {
				throw new Error(`Station ${r.ID} has two elevation reads on ${read.date}`);
			}
			readings = applyRead(readings, read);
			const id = i === 0 ? r.ID : nextVersionId++;
			const validFrom = i === 0 && beginDt && beginDt < read.date ? beginDt : read.date;
			versionIdByVisitStation.set(`${read.VisitID}|${r.ID}`, id);
			versions.push({ id, ...attributes, ...readings, validFrom, validTo: 'infinity' });
		});
		for (let i = 0; i < versions.length - 1; i++) versions[i].validTo = versions[i + 1].validFrom;
		stationValues.push(...versions);
	}

	for (const chunk of chunkArray(stationValues, 500)) {
		await db.insert(schema.stations).values(chunk).onConflictDoNothing();
	}
	console.log(
		`Seeded ${stationRows.length} stations as ${stationValues.length} versions ` +
			`from ${readRows.length} elevation reads`
	);

	// Seed SO_Read → stationVisits
	type RawSoRead = {
		VisitID: number;
		StationID: number;
		Level?: number;
		Note?: string;
		StatusID?: number;
	};
	const soReadRows = parseNdjson<RawSoRead>(`${dataDir}/SO_Read.json`);

	// Groundwater (GW) stations record level in meters; all others in feet. Route each source
	// Level into the matching column based on the station's type.
	const shortTypeByTypeId = new Map(stationTypeRows.map((r) => [r.ID, r.ShortType ?? null]));
	const shortTypeByStationId = new Map(
		stationRows.map((r) => [r.ID, shortTypeByTypeId.get(r.TypeID) ?? null])
	);
	const soReadValues = soReadRows.map((r) => {
		const isGW = shortTypeByStationId.get(r.StationID) === 'GW';
		const level = r.Level ?? null;
		return {
			visitId: r.VisitID,
			// Link to the station version created by this visit's reading.
			stationId: versionIdByVisitStation.get(`${r.VisitID}|${r.StationID}`) ?? r.StationID,
			levelMeters: isGW && level != null ? level.toFixed(3) : null,
			levelFeet: !isGW && level != null ? level.toFixed(2) : null,
			notes: r.Note ?? null,
			statusId: r.StatusID ?? null
		};
	});
	for (const chunk of chunkArray(soReadValues, 500)) {
		await db.insert(schema.stationVisits).values(chunk).onConflictDoNothing();
	}
	console.log(`Seeded ${soReadRows.length} station visits`);

	// Sync sequences so subsequent inserts get correct auto-incremented IDs
	await db.execute(sql`SELECT setval('sites_id_seq', (SELECT MAX(id) FROM sites))`);
	await db.execute(sql`SELECT setval('visits_id_seq', (SELECT MAX(id) FROM visits))`);
	await db.execute(sql`SELECT setval('stations_id_seq', (SELECT MAX(id) FROM stations))`);
	await db.execute(
		sql`SELECT setval('station_visits_id_seq', COALESCE((SELECT MAX(id) FROM station_visits), 1))`
	);
	console.log('Sequences synced');

	await client.end();
}

main().catch((err) => {
	console.error(err);
	process.exit(1);
});
