import { db } from '$lib/server/db';
import {
	visits,
	stations,
	stationVisits,
	lutStationType,
	lutStatus,
	stationVisitImportQueue,
	pressureTemperatureDepth,
	samples
} from '$lib/server/schema';
import {
	isCurrent,
	latestVersionOf,
	parseReadings,
	readingColumnsOf,
	stationVersion,
	utcMidnightOf,
	versionValidOn
} from '$lib/server/stations';
import { alias } from 'drizzle-orm/pg-core';
import { eq, asc, and, inArray, isNull, sql } from 'drizzle-orm';
import { error, redirect, fail } from '@sveltejs/kit';
import type { PageServerLoad, Actions } from './$types';
import { ensureBucket, uploadFile } from '$lib/server/storage';

/** The station version that was valid on the visit date, holding the readings in effect then. */
const versionAtVisit = alias(stations, 'version_at_visit');

export const load: PageServerLoad = async ({ params }) => {
	const visitId = parseInt(params.id);
	const svId = parseInt(params.svId);
	if (isNaN(visitId) || isNaN(svId)) throw error(404, 'Not found');

	const [visitRows, svRows, statuses, ptdRows, sampleRows, availableBottles] = await Promise.all([
		db.select({ id: visits.id, dt: visits.dt }).from(visits).where(eq(visits.id, visitId)).limit(1),
		db
			.select({
				id: stationVisits.id,
				stationId: stationVisits.stationId,
				staName: stations.staName,
				code: stations.code,
				time: stationVisits.time,
				levelMeters: stationVisits.levelMeters,
				levelFeet: stationVisits.levelFeet,
				shortType: lutStationType.shortType,
				statusId: stationVisits.statusId,
				status: lutStatus.status,
				notes: stationVisits.notes,
				elevation: {
					id: versionAtVisit.id,
					validFrom: versionAtVisit.validFrom,
					// Only the current version can be superseded by new readings.
					isCurrent: sql<boolean>`${isCurrent(versionAtVisit)}`,
					...readingColumnsOf(versionAtVisit)
				}
			})
			.from(stationVisits)
			.leftJoin(stationVersion, eq(stationVisits.stationId, stationVersion.id))
			.leftJoin(stations, latestVersionOf(stationVersion))
			.leftJoin(lutStationType, eq(stations.typeId, lutStationType.id))
			.leftJoin(lutStatus, eq(stationVisits.statusId, lutStatus.id))
			.leftJoin(visits, eq(stationVisits.visitId, visits.id))
			.leftJoin(versionAtVisit, versionValidOn(versionAtVisit, stationVersion, visits.dt))
			.where(eq(stationVisits.id, svId))
			.limit(1),
		db.select().from(lutStatus).orderBy(lutStatus.status),
		db
			.select({
				id: pressureTemperatureDepth.id,
				stationVisitId: pressureTemperatureDepth.stationVisitId,
				timestamp: pressureTemperatureDepth.timestamp,
				pressure: pressureTemperatureDepth.pressure,
				temperature: pressureTemperatureDepth.temperature,
				depth: pressureTemperatureDepth.depth,
				barometricPressure: pressureTemperatureDepth.barometricPressure,
				includeInReport: pressureTemperatureDepth.includeInReport
			})
			.from(pressureTemperatureDepth)
			.where(eq(pressureTemperatureDepth.stationVisitId, svId))
			.orderBy(asc(pressureTemperatureDepth.timestamp)),
		db
			.select()
			.from(samples)
			.where(eq(samples.stationVisitId, svId))
			.orderBy(asc(samples.sampleName)),
		db
			.select({ id: samples.id, sampleName: samples.sampleName })
			.from(samples)
			.where(and(eq(samples.visitId, visitId), isNull(samples.stationVisitId)))
			.orderBy(asc(samples.sampleName))
	]);

	if (visitRows.length === 0) throw error(404, 'Visit not found');
	if (svRows.length === 0) throw error(404, 'Station visit not found');

	return {
		visit: visitRows[0],
		stationVisit: svRows[0],
		statuses,
		ptdRecords: ptdRows,
		samples: sampleRows,
		availableBottles
	};
};

export const actions: Actions = {
	updateStationVisit: async ({ request, params }) => {
		const visitId = parseInt(params.id);
		const svId = parseInt(params.svId);
		const data = await request.formData();
		const levelRaw = (data.get('level') as string)?.trim();
		const statusIdRaw = data.get('statusId') as string;

		// Determine the target level column from the station's type, server-side.
		const stationTypeRows = await db
			.select({ shortType: lutStationType.shortType })
			.from(stationVisits)
			.leftJoin(stationVersion, eq(stationVisits.stationId, stationVersion.id))
			.leftJoin(stations, latestVersionOf(stationVersion))
			.leftJoin(lutStationType, eq(stations.typeId, lutStationType.id))
			.where(eq(stationVisits.id, svId))
			.limit(1);
		const isGW = stationTypeRows[0]?.shortType === 'GW';
		const parsedLevel = levelRaw !== '' ? parseFloat(levelRaw) : null;

		const files = data.getAll('files').filter((f): f is File => f instanceof File && f.size > 0);

		if (files.length > 0) {
			await ensureBucket('watershed');
			const keys = await Promise.all(
				files.map(async (file) => {
					const key = `station-visits/${svId}/${Date.now()}-${file.name}`;
					await uploadFile(
						'watershed',
						key,
						await file.arrayBuffer(),
						file.type || 'application/octet-stream'
					);
					return key;
				})
			);
			await db
				.insert(stationVisitImportQueue)
				.values(keys.map((key) => ({ stationVisitId: svId, uri: `s3://watershed/${key}` })));
		}

		await db
			.update(stationVisits)
			.set({
				time: (data.get('time') as string) || null,
				// numeric columns are passed as strings to postgres.js to preserve exact decimals.
				levelMeters: isGW ? (parsedLevel != null ? parsedLevel.toFixed(3) : null) : undefined,
				levelFeet: !isGW ? (parsedLevel != null ? parsedLevel.toFixed(2) : null) : undefined,
				statusId: statusIdRaw ? parseInt(statusIdRaw) : null,
				notes: (data.get('notes') as string) || null
			})
			.where(eq(stationVisits.id, svId));

		redirect(303, `/visits/${visitId}/station-visits/${svId}`);
	},

	/**
	 * Record new elevation readings for the station as of the visit date. The current version
	 * (the one valid on the visit date) is closed at the visit date and a new version holding
	 * the readings starts there; the station visit is re-pointed at it so the observations
	 * entered next belong to the new version. If the current version already starts on the
	 * visit date (e.g. it was created by an earlier save from this visit), it is corrected in
	 * place instead, since a version cannot be zero-length.
	 */
	updateElevations: async ({ request, params }) => {
		const visitId = parseInt(params.id);
		const svId = parseInt(params.svId);
		const data = await request.formData();
		const versionId = parseInt(data.get('versionId') as string);
		if (isNaN(svId) || isNaN(versionId))
			return fail(400, { elevationError: 'Missing station version' });
		const readings = parseReadings(data);

		const saved = await db.transaction(async (tx) => {
			const visitAt = utcMidnightOf(visits.dt);
			const [row] = await tx
				.select({
					current: versionAtVisit,
					visitAt,
					startsOnVisit: sql<boolean>`${versionAtVisit.validFrom} >= ${visitAt}`
				})
				.from(stationVisits)
				.innerJoin(visits, eq(stationVisits.visitId, visits.id))
				.innerJoin(stationVersion, eq(stationVisits.stationId, stationVersion.id))
				.innerJoin(versionAtVisit, versionValidOn(versionAtVisit, stationVersion, visits.dt))
				.where(
					and(
						eq(stationVisits.id, svId),
						eq(versionAtVisit.id, versionId),
						isCurrent(versionAtVisit)
					)
				)
				.limit(1);
			if (!row) return false;

			let targetId = row.current.id;
			if (row.startsOnVisit) {
				const updated = await tx
					.update(stations)
					.set(readings)
					.where(and(eq(stations.id, targetId), isCurrent()))
					.returning({ id: stations.id });
				if (updated.length === 0) return false;
			} else {
				const closed = await tx
					.update(stations)
					.set({ validTo: row.visitAt })
					.where(and(eq(stations.id, targetId), isCurrent()))
					.returning({ id: stations.id });
				if (closed.length === 0) return false;
				// eslint-disable-next-line @typescript-eslint/no-unused-vars
				const { id, validFrom, validTo, ...attributes } = row.current;
				const [inserted] = await tx
					.insert(stations)
					.values({ ...attributes, ...readings, validFrom: row.visitAt, validTo: 'infinity' })
					.returning({ id: stations.id });
				targetId = inserted.id;
			}

			await tx.update(stationVisits).set({ stationId: targetId }).where(eq(stationVisits.id, svId));
			return true;
		});

		if (!saved) {
			return fail(409, {
				elevationError: 'This station was changed since you opened it. Reload and try again.'
			});
		}

		redirect(303, `/visits/${visitId}/station-visits/${svId}`);
	},

	updatePtdExclusions: async ({ request, params }) => {
		const svId = parseInt(params.svId);
		const data = await request.formData();
		const excludedIds: number[] = JSON.parse((data.get('excludedIds') as string) || '[]');
		const includedIds: number[] = JSON.parse((data.get('includedIds') as string) || '[]');

		if (excludedIds.length > 0) {
			await db
				.update(pressureTemperatureDepth)
				.set({ includeInReport: false })
				.where(
					and(
						eq(pressureTemperatureDepth.stationVisitId, svId),
						inArray(pressureTemperatureDepth.id, excludedIds)
					)
				);
		}
		if (includedIds.length > 0) {
			await db
				.update(pressureTemperatureDepth)
				.set({ includeInReport: true })
				.where(
					and(
						eq(pressureTemperatureDepth.stationVisitId, svId),
						inArray(pressureTemperatureDepth.id, includedIds)
					)
				);
		}
		return {};
	},

	addPtd: async ({ request, params }) => {
		const svId = parseInt(params.svId);
		const data = await request.formData();
		const pressureRaw = (data.get('pressure') as string)?.trim();
		const temperatureRaw = (data.get('temperature') as string)?.trim();
		const depthRaw = (data.get('depth') as string)?.trim();

		await db.insert(pressureTemperatureDepth).values({
			stationVisitId: svId,
			pressure: pressureRaw !== '' ? parseFloat(pressureRaw) : null,
			temperature: temperatureRaw !== '' ? parseFloat(temperatureRaw) : null,
			depth: depthRaw !== '' ? parseFloat(depthRaw) : null
		});

		return {};
	},

	updatePtd: async ({ request }) => {
		const data = await request.formData();
		const ptdId = parseInt(data.get('ptdId') as string);
		const pressureRaw = (data.get('pressure') as string)?.trim();
		const temperatureRaw = (data.get('temperature') as string)?.trim();
		const depthRaw = (data.get('depth') as string)?.trim();

		await db
			.update(pressureTemperatureDepth)
			.set({
				pressure: pressureRaw !== '' ? parseFloat(pressureRaw) : null,
				temperature: temperatureRaw !== '' ? parseFloat(temperatureRaw) : null,
				depth: depthRaw !== '' ? parseFloat(depthRaw) : null
			})
			.where(eq(pressureTemperatureDepth.id, ptdId));

		return {};
	},

	deletePtd: async ({ request }) => {
		const data = await request.formData();
		const ptdId = parseInt(data.get('ptdId') as string);
		await db.delete(pressureTemperatureDepth).where(eq(pressureTemperatureDepth.id, ptdId));
		return {};
	},

	addSample: async ({ request, params }) => {
		const visitId = parseInt(params.id);
		const svId = parseInt(params.svId);
		const data = await request.formData();
		const sampleId = parseInt(data.get('sampleId') as string);

		if (isNaN(sampleId)) return fail(400, { error: 'Please select a bottle' });

		// Only assign a bottle that belongs to this visit and is still unassigned.
		const result = await db
			.update(samples)
			.set({
				stationVisitId: svId,
				notes: (data.get('notes') as string) || null
			})
			.where(
				and(eq(samples.id, sampleId), eq(samples.visitId, visitId), isNull(samples.stationVisitId))
			)
			.returning({ id: samples.id });

		if (result.length === 0) return fail(400, { error: 'That bottle is not available' });

		return {};
	}
};
