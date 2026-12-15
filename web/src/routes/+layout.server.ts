import { db } from '$lib/server/db';
import { programs } from '$lib/server/schema';
import { selectedProgramId } from '$lib/server/programs';
import { asc } from 'drizzle-orm';
import type { LayoutServerLoad } from './$types';

export const load: LayoutServerLoad = async ({ cookies }) => {
	const allPrograms = await db.select().from(programs).orderBy(asc(programs.shortName));
	const selected = selectedProgramId(cookies);
	return {
		programs: allPrograms,
		// A program deleted since the cookie was set falls back to all programs.
		selectedProgramId: allPrograms.some((p) => p.id === selected) ? selected : null
	};
};
