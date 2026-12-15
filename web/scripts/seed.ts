// Seeds the lookup tables from data/. Sites, stations, visits and station visits are loaded
// separately, per site, by scripts/ingest.ts. Idempotent: existing rows are left alone.
import { resolve } from 'path';
import postgres from 'postgres';
import { drizzle } from 'drizzle-orm/postgres-js';
import { count, eq, sql } from 'drizzle-orm';
import * as schema from '../src/lib/server/schema.js';
import { parseNdjson, type RawStationType } from './lib/access.js';

const connectionString = process.env.DATABASE_URL;
if (!connectionString) throw new Error('DATABASE_URL is not set');

const client = postgres(connectionString);
const db = drizzle(client, { schema });

const dataDir = resolve(import.meta.dirname, '../../data');

async function main() {
	const siteTypeRows = parseNdjson<{ ID: number; SiteType: string }>(
		`${dataDir}/LUT_SiteType.json`
	);
	await db
		.insert(schema.lutSiteType)
		.values(siteTypeRows.map((r) => ({ id: r.ID, siteType: r.SiteType })))
		.onConflictDoNothing();
	console.log(`Seeded ${siteTypeRows.length} site types`);

	const countyRows = parseNdjson<{ CNTYCODE: number; CNTYNAME: string }>(
		`${dataDir}/LUT_County_Names.json`
	);
	await db
		.insert(schema.lutCountyNames)
		.values(countyRows.map((r) => ({ cntycode: r.CNTYCODE, cntyname: r.CNTYNAME })))
		.onConflictDoNothing();
	console.log(`Seeded ${countyRows.length} county names`);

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

	const stationTypeRows = parseNdjson<RawStationType>(`${dataDir}/LUT_Station_Type.json`);
	await db
		.insert(schema.lutStationType)
		.values(
			stationTypeRows.map((r) => ({ id: r.ID, type: r.Type, shortType: r.ShortType ?? null }))
		)
		.onConflictDoNothing();
	console.log(`Seeded ${stationTypeRows.length} station types`);

	type RawLocationType = { ID: number; LocationType: string };
	const locationTypeRows = parseNdjson<RawLocationType>(`${dataDir}/LUT_LocationType.json`);
	await db
		.insert(schema.lutLocationType)
		.values(locationTypeRows.map((r) => ({ id: r.ID, locationType: r.LocationType })))
		.onConflictDoNothing();
	console.log(`Seeded ${locationTypeRows.length} location types`);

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

	type RawStatus = { ID: number; Status: string };
	const statusRows = parseNdjson<RawStatus>(`${dataDir}/LUT_Status.json`);
	await db
		.insert(schema.lutStatus)
		.values(statusRows.map((r) => ({ id: r.ID, status: r.Status })))
		.onConflictDoNothing();
	console.log(`Seeded ${statusRows.length} statuses`);

	type RawBoringMethod = { ID: number; BoringMethod: string };
	const boringMethodRows = parseNdjson<RawBoringMethod>(`${dataDir}/LUT_BoringMethod.json`);
	await db
		.insert(schema.lutBoringMethod)
		.values(boringMethodRows.map((r) => ({ id: r.ID, boringMethod: r.BoringMethod })))
		.onConflictDoNothing();
	console.log(`Seeded ${boringMethodRows.length} boring methods`);

	await seedPrograms();

	await client.end();
}

const PROGRAMS = [
	{ shortName: 'IDOT', longName: 'Illinois Department of Transport' },
	{ shortName: 'IDNR', longName: 'Illinois Department of Natural Resources' },
	{ shortName: 'Tollway', longName: 'Illinois Tollway' }
];

async function seedPrograms() {
	await db.insert(schema.programs).values(PROGRAMS).onConflictDoNothing();
	console.log(`Seeded ${PROGRAMS.length} programs`);

	const [idot] = await db
		.select({ id: schema.programs.id })
		.from(schema.programs)
		.where(eq(schema.programs.shortName, 'IDOT'));

	// Rows ingested before Access IDs were scoped by program all came from the IDOT database.
	// Ingest always sets the program now, so this only ever touches those older rows.
	for (const table of ['sites', 'visits', 'stations']) {
		const updated = await db.execute(
			sql`UPDATE ${sql.identifier(table)} SET legacy_program_id = ${idot.id}
				WHERE legacy_id IS NOT NULL AND legacy_program_id IS NULL`
		);
		if (updated.count > 0) console.log(`Marked ${updated.count} ingested ${table} as IDOT's`);
	}

	// One-time backfill: sites that predate programs are all IDOT. Only runs while no site has
	// a program yet, so it never re-adds IDOT to a site that was later taken out of it.
	const [{ n }] = await db.select({ n: count() }).from(schema.sitePrograms);
	if (n > 0) return;
	const added = await db.execute(
		sql`INSERT INTO site_programs (site_id, program_id) SELECT id, ${idot.id} FROM sites`
	);
	console.log(`Added ${added.count} existing sites to IDOT`);
}

main().catch((err) => {
	console.error(err);
	process.exit(1);
});
