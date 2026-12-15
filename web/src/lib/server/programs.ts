import type { Cookies } from '@sveltejs/kit';
import { eq, inArray, type SQL } from 'drizzle-orm';
import { db } from '$lib/server/db';
import { sitePrograms, sites } from '$lib/server/schema';

/** Cookie holding the program chosen in the header: a program id, or absent/"all" for all. */
export const PROGRAM_COOKIE = 'program';

/** The program chosen in the header, or null for all programs. */
export function selectedProgramId(cookies: Cookies): number | null {
	const id = parseInt(cookies.get(PROGRAM_COOKIE) ?? '');
	return isNaN(id) ? null : id;
}

/** Condition restricting `sites.id` to members of the program; undefined (no filter) for null. */
export function siteInProgram(programId: number | null): SQL | undefined {
	if (programId === null) return undefined;
	return inArray(
		sites.id,
		db
			.select({ id: sitePrograms.siteId })
			.from(sitePrograms)
			.where(eq(sitePrograms.programId, programId))
	);
}

type Tx = Parameters<Parameters<typeof db.transaction>[0]>[0];

/** Replace a site's program memberships. */
export async function setSitePrograms(tx: Tx, siteId: number, programIds: number[]) {
	await tx.delete(sitePrograms).where(eq(sitePrograms.siteId, siteId));
	const ids = [...new Set(programIds.filter((id) => !isNaN(id)))];
	if (ids.length > 0) {
		await tx.insert(sitePrograms).values(ids.map((programId) => ({ siteId, programId })));
	}
}

/** Program ids ticked on a form (checkboxes named `programIds`). */
export function formProgramIds(data: FormData): number[] {
	return data.getAll('programIds').map((v) => parseInt(v as string));
}
