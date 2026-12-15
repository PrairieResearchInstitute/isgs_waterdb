// Loads sites from one program's Access exports (see scripts/export_access.py): the site, its
// visits, its stations (versioned by their elevation reads) and its station visits. Lookup
// tables and programs must already be seeded (scripts/seed.ts).
//
// Rows keep their Access ID in legacy_id and the program in legacy_program_id; Postgres assigns
// the primary keys, so sites can be ingested one at a time, in any order, alongside rows created
// in the app. Each Access database numbers its rows from 1, so a site is matched by
// (program, Access ID), and only the given program's sites are ever skipped, replaced or cleared.
//
//   npm run db:ingest -- --program IDOT (--site 112 | --isgs 91 | --name "Max Creek" ... | --all)
//                        [--append (default) | --replace | --clear]
//                        [--data-dir ../data/db_IDOT] [--yes] [--dry-run]
import { existsSync } from 'fs';
import { resolve } from 'path';
import { parseArgs } from 'util';
import { createInterface } from 'readline/promises';
import postgres from 'postgres';
import { drizzle } from 'drizzle-orm/postgres-js';
import { and, eq, inArray, sql, type SQL } from 'drizzle-orm';
import * as schema from '../src/lib/server/schema.js';
import {
	applyRead,
	chunkArray,
	emptyReadings,
	parseDate,
	parseNdjson,
	parseTime,
	type RawDlRead,
	type RawElevationRead,
	type RawImport,
	type RawLevelRead,
	type RawProject,
	type RawStation,
	type RawVisit,
	type Readings
} from './lib/access.js';

const USAGE = `Usage: npm run db:ingest -- --program <name> (--site <id> | --isgs <num> | --name <name> ... | --all) [options]

Program (required):
  --program <name>  Short name of the program whose Access database the exports came from,
                    e.g. IDOT or IDNR (see Maintenance > Programs). Loaded sites are added to it.

Site selection (repeatable, combinable):
  --site <id>    Access Projects.ID
  --isgs <num>   Projects.ISGS_Num; selects every project with that number
  --name <name>  Projects.ISGS_Name, ignoring case and extra spaces; selects every project
                 with that name
  --all          Every project in Projects.json

Modes (pick one):
  --append    Load selected sites that are not in the database yet (default).
              Sites already ingested are skipped, so reruns are safe.
  --replace   Delete the selected sites, then load them again.
  --clear     Delete the selected sites only.

Options:
  --data-dir <dir>  Directory with the program's NDJSON exports (default: ../data/db_IDOT)
  --yes             Do not ask before deleting
  --dry-run         Report what would happen; change nothing
  --help            Show this message

Deleting a site also deletes everything attached to it in the app: visits, station visits,
pressure/temperature/depth data, samples and sonde data.`;

type Mode = 'append' | 'replace' | 'clear';
type Db = ReturnType<typeof drizzle<typeof schema>>;
type Tx = Parameters<Parameters<Db['transaction']>[0]>[0];

function parseCli() {
	const { values } = parseArgs({
		options: {
			program: { type: 'string' },
			site: { type: 'string', multiple: true, default: [] },
			isgs: { type: 'string', multiple: true, default: [] },
			name: { type: 'string', multiple: true, default: [] },
			all: { type: 'boolean', default: false },
			append: { type: 'boolean', default: false },
			replace: { type: 'boolean', default: false },
			clear: { type: 'boolean', default: false },
			'data-dir': {
				type: 'string',
				default: resolve(import.meta.dirname, '../../data/db_IDOT')
			},
			yes: { type: 'boolean', default: false },
			'dry-run': { type: 'boolean', default: false },
			help: { type: 'boolean', default: false }
		}
	});
	if (values.help) {
		console.log(USAGE);
		process.exit(0);
	}
	const modes = (['append', 'replace', 'clear'] as const).filter((m) => values[m]);
	if (modes.length > 1) usageError('Pick only one of --append, --replace, --clear');
	const program = values.program?.trim();
	if (!program) usageError('Pass --program with the program the exports came from');
	const selected = values.site.length + values.isgs.length + values.name.length > 0;
	if (values.all === selected) usageError('Pass --site/--isgs/--name or --all');
	const siteIds = values.site.map((v) => {
		const id = Number(v);
		if (!Number.isInteger(id)) usageError(`--site takes an Access Project ID, not "${v}"`);
		return id;
	});
	return {
		program,
		siteIds,
		isgsNums: values.isgs.map((v) => v.trim()),
		names: values.name,
		all: values.all,
		mode: (modes[0] ?? 'append') as Mode,
		dataDir: resolve(values['data-dir']),
		yes: values.yes,
		dryRun: values['dry-run']
	};
}

function usageError(message: string): never {
	console.error(`${message}\n\n${USAGE}`);
	process.exit(2);
}

// ---- Source data ----

type AccessData = ReturnType<typeof loadAccessData>;

function loadAccessData(dataDir: string) {
	const read = <T>(name: string): T[] => {
		const path = `${dataDir}/${name}.json`;
		if (!existsSync(path)) {
			throw new UserError(`${path} not found; run scripts/export_access.py first`);
		}
		return parseNdjson<T>(path);
	};
	return {
		projects: read<RawProject>('Projects'),
		visits: read<RawVisit>('Visits'),
		stations: read<RawStation>('Stations'),
		elevationReads: read<RawElevationRead>('Elevation_Reads'),
		soReads: read<RawLevelRead>('SO_Read'),
		stReads: read<RawLevelRead>('ST_Read'),
		dlReads: read<RawDlRead>('DL_Read'),
		imports: read<RawImport>('Imports')
	};
}

class UserError extends Error {}

/** Name for matching: case and runs of whitespace (including trailing spaces) don't count. */
const normalizeName = (name: string | null | undefined) =>
	(name ?? '').trim().replace(/\s+/g, ' ').toLowerCase();

function selectProjects(
	data: AccessData,
	siteIds: number[],
	isgsNums: string[],
	names: string[],
	all: boolean
): RawProject[] {
	if (all) return [...data.projects].sort((a, b) => a.ID - b.ID);
	const selected = new Map<number, RawProject>();
	for (const id of siteIds) {
		const project = data.projects.find((p) => p.ID === id);
		if (!project) throw new UserError(`No project with ID ${id} in Projects.json`);
		selected.set(id, project);
	}
	for (const num of isgsNums) {
		const matches = data.projects.filter((p) => p.ISGS_Num?.trim() === num);
		if (matches.length === 0)
			throw new UserError(`No project with ISGS_Num "${num}" in Projects.json`);
		for (const p of matches) selected.set(p.ID, p);
	}
	for (const name of names) {
		const matches = data.projects.filter((p) => normalizeName(p.ISGS_Name) === normalizeName(name));
		if (matches.length === 0)
			throw new UserError(`No project with ISGS_Name "${name}" in Projects.json`);
		for (const p of matches) selected.set(p.ID, p);
	}
	return [...selected.values()].sort((a, b) => a.ID - b.ID);
}

// ---- Planning: what one site turns into, still keyed by Access IDs ----

type StationVersion = Omit<typeof schema.stations.$inferInsert, 'id' | 'siteId'>;

type StationVisitPlan = {
	legacyVisitId: number;
	legacyStationId: number;
	/** Index into the station's versions. */
	versionIndex: number;
	values: Omit<typeof schema.stationVisits.$inferInsert, 'id' | 'visitId' | 'stationId'>;
	sources: string[];
};

type SitePlan = {
	project: RawProject;
	site: Omit<typeof schema.sites.$inferInsert, 'id'>;
	initials: string[];
	visits: Omit<typeof schema.visits.$inferInsert, 'id' | 'siteId'>[];
	/** Versions of each station, oldest first, by Access station ID. */
	stations: Map<number, StationVersion[]>;
	stationVisits: StationVisitPlan[];
	skippedPairs: string[];
};

const pairKey = (visitId: number, stationId: number) => `${visitId}|${stationId}`;

function indexByPair<T extends { VisitID: number; StationID: number | null | undefined }>(
	rows: T[]
): Map<string, T> {
	const map = new Map<string, T>();
	for (const r of rows) {
		if (r.StationID != null) map.set(pairKey(r.VisitID, r.StationID), r);
	}
	return map;
}

/** Short type (GW, SW, ...) of each station type, from the seeded lut_station_type. */
type ShortTypes = Map<number, string | null>;

function planSite(
	data: AccessData,
	project: RawProject,
	seededAt: string,
	shortTypeByTypeId: ShortTypes
): SitePlan {
	const visitRows = data.visits.filter((v) => v.ProjectID === project.ID);
	const stationRows = data.stations
		.filter((s) => s.ProjectID === project.ID)
		.sort((a, b) => a.ID - b.ID);
	const visitById = new Map(visitRows.map((v) => [v.ID, v]));
	const stationById = new Map(stationRows.map((s) => [s.ID, s]));
	const allVisitDates = new Map(data.visits.map((v) => [v.ID, parseDate(v.DT)]));
	const visitDate = (visitId: number) => allVisitDates.get(visitId) ?? null;

	const site = {
		legacyId: project.ID,
		isgsNum: project.ISGS_Num ?? null,
		idotName: project.IDOT_Name ?? null,
		isgsName: project.ISGS_Name ?? project.IDOT_Name ?? `Site ${project.ID}`,
		beginDt: parseDate(project.BeginDT),
		endDt: parseDate(project.EndDT),
		faNum: project.FA_num ?? null,
		county: project.County ? parseInt(project.County) : null,
		typeId: project.TypeID ?? null,
		seqCode: project.SeqCode ?? null
	};

	const visits = visitRows.map((r) => ({
		legacyId: r.ID,
		dt: parseDate(r.DT),
		by: r.By,
		note: r.Note ?? null,
		reviewedBy: r.ReviewedBy ?? null,
		reviewedDate: parseDate(r.ReviewedDate)
	}));

	const initials = Array.from(
		new Set([
			...visitRows.flatMap((r) => [r.By, ...(r.ReviewedBy ? [r.ReviewedBy] : [])]),
			...stationRows.map((r) => r.Initials)
		])
	);

	// Stations are a slowly changing dimension keyed by (site_id, code), so a code may be used
	// by only one current station per site. The source data reuses some codes at a site for
	// stations of different types: the lowest ID keeps the code, and later duplicates get
	// `${code}-${typeId}`. Missing codes fall back to the station ID.
	const stationCodes = new Map<number, string>();
	const usedCodes = new Set<string>();
	for (const r of stationRows) {
		let code = r.Code?.trim() || String(r.ID);
		if (usedCodes.has(code)) {
			const renamed = `${code}-${r.TypeID}`;
			console.warn(
				`  Station ${r.ID}: code "${code}" already used at site ${project.ID}; using "${renamed}"`
			);
			code = renamed;
		}
		usedCodes.add(code);
		stationCodes.set(r.ID, code);
	}

	// Elevation readings for this site's stations, oldest first per station.
	const readsByStation = new Map<number, (RawElevationRead & { date: string })[]>();
	for (const r of data.elevationReads) {
		if (r.StationID == null || !stationById.has(r.StationID)) continue;
		const date = visitDate(r.VisitID);
		if (!date) {
			throw new Error(
				`Elevation read for station ${r.StationID} has no date for visit ${r.VisitID}`
			);
		}
		const list = readsByStation.get(r.StationID) ?? [];
		list.push({ ...r, date });
		readsByStation.set(r.StationID, list);
	}
	for (const list of readsByStation.values()) {
		list.sort((a, b) => a.date.localeCompare(b.date) || a.VisitID - b.VisitID);
	}

	// The reading history is the version history. Version 1 holds the station attributes plus
	// the first reading; each later reading adds a version valid from its visit date. Reading
	// groups a visit did not record are carried forward from the previous version.
	const stations = new Map<number, StationVersion[]>();
	const versionIndexByPair = new Map<string, number>();
	for (const r of stationRows) {
		const attributes = {
			legacyId: r.ID,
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
			stations.set(r.ID, [
				{
					...attributes,
					...emptyReadings(),
					validFrom: beginDt ?? seededAt,
					validTo: 'infinity'
				}
			]);
			continue;
		}

		const versions: StationVersion[] = [];
		let readings: Readings = emptyReadings();
		reads.forEach((read, i) => {
			if (i > 0 && read.date === reads[i - 1].date) {
				throw new Error(`Station ${r.ID} has two elevation reads on ${read.date}`);
			}
			readings = applyRead(readings, read);
			const validFrom = i === 0 && beginDt && beginDt < read.date ? beginDt : read.date;
			versionIndexByPair.set(pairKey(read.VisitID, r.ID), i);
			versions.push({ ...attributes, ...readings, validFrom, validTo: 'infinity' });
		});
		for (let i = 0; i < versions.length - 1; i++) versions[i].validTo = versions[i + 1].validFrom;
		stations.set(r.ID, versions);
	}

	// Station visits: one per (visit, station) pair recorded in any per-visit Access table.
	const elevationByPair = indexByPair(data.elevationReads);
	const soByPair = indexByPair(data.soReads);
	const stByPair = indexByPair(data.stReads);
	const dlByPair = indexByPair(data.dlReads);
	const pairSources = new Map<string, Set<string>>();
	const addPairs = (
		source: string,
		rows: { VisitID?: number | null; StationID?: number | null }[]
	) => {
		for (const r of rows) {
			if (r.VisitID == null || r.StationID == null || !visitById.has(r.VisitID)) continue;
			const key = pairKey(r.VisitID, r.StationID);
			const sources = pairSources.get(key) ?? new Set<string>();
			sources.add(source);
			pairSources.set(key, sources);
		}
	};
	addPairs('elevation', data.elevationReads);
	addPairs('DL_Read', data.dlReads);
	addPairs('Imports', data.imports);
	addPairs('ST_Read', data.stReads);

	// Groundwater (GW) stations record level in meters; all others in feet.
	const stationVisits: StationVisitPlan[] = [];
	const skippedPairs: string[] = [];
	for (const [key, sources] of pairSources) {
		const [legacyVisitId, legacyStationId] = key.split('|').map(Number);
		const station = stationById.get(legacyStationId);
		if (!station) {
			skippedPairs.push(
				`visit ${legacyVisitId} / station ${legacyStationId} (station not at site; ${[...sources].join(', ')})`
			);
			continue;
		}
		const versions = stations.get(legacyStationId)!;
		const date = visitDate(legacyVisitId);
		let versionIndex = versionIndexByPair.get(key);
		if (versionIndex === undefined && date) {
			const found = versions.findIndex(
				(v) => v.validFrom! <= date && (v.validTo === 'infinity' || date < v.validTo!)
			);
			if (found >= 0) versionIndex = found;
		}

		const so = soByPair.get(key);
		const elevation = elevationByPair.get(key);
		const dl = dlByPair.get(key);
		const st = stByPair.get(key);
		const isGW = shortTypeByTypeId.get(station.TypeID) === 'GW';
		const level = so?.Level ?? null;
		// Status and notes from the first table that recorded either, in order of preference.
		const remark = [
			so && { status: so.StatusID, note: so.Note },
			elevation && { status: elevation.WL_StatusID, note: elevation.WL_Note },
			dl && { status: dl.StatusID, note: dl.Note },
			st && { status: st.StatusID, note: st.Note }
		].find((r) => r && (r.status != null || r.note != null));

		stationVisits.push({
			legacyVisitId,
			legacyStationId,
			versionIndex: versionIndex ?? 0,
			values: {
				levelMeters: isGW && level != null ? level.toFixed(3) : null,
				levelFeet: !isGW && level != null ? level.toFixed(2) : null,
				statusId: remark?.status ?? null,
				notes: remark?.note ?? null,
				time: parseTime(elevation?.WL_TimeOfWL) ?? parseTime(dl?.TimeOfDL)
			},
			sources: [...sources]
		});
	}

	return { project, site, initials, visits, stations, stationVisits, skippedPairs };
}

function describePlan(plan: SitePlan): string {
	const versions = [...plan.stations.values()].reduce((n, v) => n + v.length, 0);
	const bySource = new Map<string, number>();
	for (const sv of plan.stationVisits) {
		for (const s of sv.sources) bySource.set(s, (bySource.get(s) ?? 0) + 1);
	}
	const sources = [...bySource].map(([s, n]) => `${s} ${n}`).join(', ');
	return (
		`${plan.visits.length} visits, ${plan.stations.size} stations (${versions} versions), ` +
		`${plan.stationVisits.length} station visits` +
		(sources ? ` [${sources}]` : '')
	);
}

// ---- Writing ----

async function insertSite(tx: Tx, plan: SitePlan, programId: number): Promise<number> {
	const legacyProgramId = programId;
	const [site] = await tx
		.insert(schema.sites)
		.values({ ...plan.site, legacyProgramId })
		.returning({ id: schema.sites.id });
	await tx.insert(schema.sitePrograms).values({ siteId: site.id, programId });

	if (plan.initials.length > 0) {
		await tx
			.insert(schema.lutcInitials)
			.values(plan.initials.map((i) => ({ initials: i, firstName: null, lastName: null })))
			.onConflictDoNothing();
	}

	const visitIdByLegacy = new Map<number, number>();
	for (const chunk of chunkArray(plan.visits, 500)) {
		const rows = await tx
			.insert(schema.visits)
			.values(chunk.map((v) => ({ ...v, siteId: site.id, legacyProgramId })))
			.returning({ id: schema.visits.id, legacyId: schema.visits.legacyId });
		for (const r of rows) visitIdByLegacy.set(r.legacyId!, r.id);
	}

	// One insert per station so each version's new id is known without relying on the order of
	// RETURNING rows.
	const versionIdsByLegacy = new Map<number, number[]>();
	for (const [legacyId, versions] of plan.stations) {
		const ids: number[] = [];
		for (const v of versions) {
			const [row] = await tx
				.insert(schema.stations)
				.values({ ...v, siteId: site.id, legacyProgramId })
				.returning({ id: schema.stations.id });
			ids.push(row.id);
		}
		versionIdsByLegacy.set(legacyId, ids);
	}

	const stationVisitRows = plan.stationVisits.map((sv) => ({
		...sv.values,
		visitId: visitIdByLegacy.get(sv.legacyVisitId)!,
		stationId: versionIdsByLegacy.get(sv.legacyStationId)![sv.versionIndex]
	}));
	for (const chunk of chunkArray(stationVisitRows, 500)) {
		await tx.insert(schema.stationVisits).values(chunk);
	}

	return site.id;
}

// Everything attached to a site, in the order it must be deleted.
function siteDependents(siteId: number): [string, SQL][] {
	const visitIds = sql`SELECT id FROM visits WHERE site_id = ${siteId}`;
	const stationIds = sql`SELECT id FROM stations WHERE site_id = ${siteId}`;
	const stationVisitIds = sql`SELECT id FROM station_visits
		WHERE visit_id IN (${visitIds}) OR station_id IN (${stationIds})`;
	const sampleIds = sql`SELECT id FROM samples
		WHERE visit_id IN (${visitIds}) OR station_visit_id IN (${stationVisitIds})`;
	return [
		['sonde_data', sql`sample_id IN (${sampleIds})`],
		['sonde_import_queue', sql`sample_id IN (${sampleIds})`],
		['samples', sql`id IN (${sampleIds})`],
		['station_visit_import_queue', sql`station_visit_id IN (${stationVisitIds})`],
		['pressure_temperature_depth', sql`station_visit_id IN (${stationVisitIds})`],
		['station_visits', sql`id IN (${stationVisitIds})`],
		['stations', sql`site_id = ${siteId}`],
		['visits', sql`site_id = ${siteId}`],
		['site_programs', sql`site_id = ${siteId}`],
		['sites', sql`id = ${siteId}`]
	];
}

async function countSiteRows(db: Db, siteId: number): Promise<[string, number][]> {
	const counts: [string, number][] = [];
	for (const [table, where] of siteDependents(siteId)) {
		const [row] = await db.execute<{ n: number }>(
			sql`SELECT count(*)::int AS n FROM ${sql.identifier(table)} WHERE ${where}`
		);
		counts.push([table, row.n]);
	}
	return counts;
}

async function deleteSite(tx: Tx, siteId: number): Promise<void> {
	for (const [table, where] of siteDependents(siteId)) {
		await tx.execute(sql`DELETE FROM ${sql.identifier(table)} WHERE ${where}`);
	}
}

async function confirm(question: string): Promise<boolean> {
	if (!process.stdin.isTTY) {
		console.error('Refusing to delete without a terminal to confirm; pass --yes');
		return false;
	}
	const rl = createInterface({ input: process.stdin, output: process.stdout });
	const answer = await rl.question(`${question} [y/N] `);
	rl.close();
	return /^y(es)?$/i.test(answer.trim());
}

// ---- Main ----

async function main() {
	const options = parseCli();
	const connectionString = process.env.DATABASE_URL;
	if (!connectionString) throw new Error('DATABASE_URL is not set');

	const data = loadAccessData(options.dataDir);
	const projects = selectProjects(
		data,
		options.siteIds,
		options.isgsNums,
		options.names,
		options.all
	);
	const seededAt = new Date().toISOString();

	const client = postgres(connectionString, { onnotice: () => {} });
	const db = drizzle(client, { schema });
	try {
		const allPrograms = await db.select().from(schema.programs);
		const program = allPrograms.find(
			(p) => p.shortName.toLowerCase() === options.program.toLowerCase()
		);
		if (!program) {
			const known = allPrograms.map((p) => p.shortName).join(', ') || 'none; run npm run db:seed';
			throw new UserError(`No program "${options.program}" (known: ${known})`);
		}
		console.log(`Program ${program.shortName}, exports in ${options.dataDir}`);

		const shortTypeByTypeId: ShortTypes = new Map(
			(await db.select().from(schema.lutStationType)).map((t) => [t.id, t.shortType])
		);
		if (shortTypeByTypeId.size === 0) {
			throw new UserError('lut_station_type is empty; run npm run db:seed first');
		}

		// Only this program's sites: the same Access ID belongs to a different site in another
		// program's database.
		const existing = await db
			.select({ id: schema.sites.id, legacyId: schema.sites.legacyId })
			.from(schema.sites)
			.where(
				and(
					eq(schema.sites.legacyProgramId, program.id),
					inArray(
						schema.sites.legacyId,
						projects.map((p) => p.ID)
					)
				)
			);
		const siteIdByLegacy = new Map(existing.map((s) => [s.legacyId!, s.id]));

		// Deletions first, confirmed once for all selected sites.
		if (options.mode !== 'append') {
			const toDelete = projects.filter((p) => siteIdByLegacy.has(p.ID));
			if (toDelete.length > 0) {
				console.log('Will delete:');
				for (const p of toDelete) {
					const counts = await countSiteRows(db, siteIdByLegacy.get(p.ID)!);
					const summary = counts
						.filter(([, n]) => n > 0)
						.map(([t, n]) => `${t} ${n}`)
						.join(', ');
					console.log(`  site ${p.ID} (${p.ISGS_Num ?? '-'} ${p.ISGS_Name ?? ''}): ${summary}`);
				}
				if (options.dryRun) {
					console.log('(dry run: nothing deleted)');
				} else {
					if (!options.yes && !(await confirm('Delete these sites and all their data?'))) {
						console.log('Aborted');
						return;
					}
					for (const p of toDelete) {
						await db.transaction((tx) => deleteSite(tx, siteIdByLegacy.get(p.ID)!));
						siteIdByLegacy.delete(p.ID);
						console.log(`Deleted site ${p.ID}`);
					}
				}
			} else {
				console.log('None of the selected sites are in the database; nothing to delete');
			}
			if (options.mode === 'clear') return;
		}

		let loaded = 0;
		let skipped = 0;
		for (const project of projects) {
			const label = `site ${project.ID} (${project.ISGS_Num ?? '-'} ${project.ISGS_Name ?? ''})`;
			if (siteIdByLegacy.has(project.ID) && !(options.dryRun && options.mode === 'replace')) {
				console.log(`Skipping ${label}: already ingested (use --replace to reload)`);
				skipped++;
				continue;
			}
			console.log(`Loading ${label}`);
			const plan = planSite(data, project, seededAt, shortTypeByTypeId);
			for (const s of plan.skippedPairs) console.warn(`  Skipped station visit: ${s}`);
			if (!options.dryRun) {
				const siteId = await db.transaction((tx) => insertSite(tx, plan, program.id));
				console.log(`  Site id ${siteId}: ${describePlan(plan)}`);
			} else {
				console.log(`  Would load ${describePlan(plan)}`);
			}
			loaded++;
		}
		console.log(
			`${options.dryRun ? 'Dry run: would load' : 'Loaded'} ${loaded} site(s), skipped ${skipped}`
		);
	} finally {
		await client.end();
	}
}

main().catch((err) => {
	console.error(err instanceof UserError ? err.message : err);
	process.exit(1);
});
