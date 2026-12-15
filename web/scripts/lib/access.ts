// Shared helpers for loading the NDJSON exports of the Access database in data/
// (see scripts/export_access.py).
import { readFileSync } from 'fs';
import type * as schema from '../../src/lib/server/schema.js';

export function parseNdjson<T>(filePath: string): T[] {
	return readFileSync(filePath, 'utf-8')
		.split('\n')
		.filter((l) => l.trim())
		.map((l) => JSON.parse(l) as T);
}

export function chunkArray<T>(arr: T[], size: number): T[][] {
	const chunks: T[][] = [];
	for (let i = 0; i < arr.length; i += size) chunks.push(arr.slice(i, i + size));
	return chunks;
}

export function parseDate(raw: string | undefined | null): string | null {
	if (!raw) return null;
	// Format: "MM/DD/YY HH:MM:SS" or "MM/DD/YYYY HH:MM:SS"
	const match = raw.match(/^(\d{1,2})\/(\d{1,2})\/(\d{2,4})/);
	if (!match) return null;
	const [, mm, dd, yy] = match;
	const year = yy.length === 2 ? (parseInt(yy) < 50 ? `20${yy}` : `19${yy}`) : yy;
	return `${year}-${mm.padStart(2, '0')}-${dd.padStart(2, '0')}`;
}

export function parseTime(raw: string | undefined | null): string | null {
	if (!raw) return null;
	// Access stores time-only values on the 12/30/1899 epoch: "12/30/99 HH:MM:SS".
	const match = raw.match(/(\d{1,2}):(\d{2})(?::(\d{2}))?$/);
	if (!match) return null;
	const [, hh, mm, ss] = match;
	return `${hh.padStart(2, '0')}:${mm}:${ss ?? '00'}`;
}

// ---- Access row shapes ----

export type RawProject = {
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

export type RawVisit = {
	ID: number;
	ProjectID: number;
	DT: string;
	By: string;
	Note?: string;
	ReviewedBy?: string;
	ReviewedDate?: string;
};

export type RawStation = {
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

export type RawStationType = { ID: number; Type: string; ShortType?: string };

/** One row of a per-visit station table: SO_Read, ST_Read. */
export type RawLevelRead = {
	VisitID: number;
	StationID: number;
	Level?: number;
	Note?: string;
	StatusID?: number;
};

export type RawDlRead = {
	VisitID: number;
	StationID: number;
	TimeOfDL?: string;
	StatusID?: number;
	Note?: string;
};

export type RawImport = { ID: number; VisitID?: number | null; StationID?: number | null };

// One row of data/db_<program>/Elevation_Reads.json (see scripts/export_elevation_reads.py): the SO, MPE,
// MPO, WL and LSE read tables joined on (VisitID, StationID).
type ReadPrefix = 'SO' | 'MPE' | 'MPO' | 'WL' | 'LSE';
export type RawElevationRead = {
	VisitID: number;
	StationID: number | null;
	WL_TimeOfWL: string | null;
} & Record<`${ReadPrefix}_Level` | `${ReadPrefix}_StatusID`, number | null> &
	Record<`${ReadPrefix}_Note`, string | null>;

// ---- Station elevation readings ----

export type Readings = Pick<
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

export function emptyReadings(): Readings {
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
export function applyRead(previous: Readings, r: RawElevationRead): Readings {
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
