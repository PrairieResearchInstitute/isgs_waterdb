import { db } from '$lib/server/db';
import { programs, sitePrograms } from '$lib/server/schema';
import { asc, count, eq } from 'drizzle-orm';
import { fail, redirect } from '@sveltejs/kit';
import type { PageServerLoad, Actions } from './$types';

export const load: PageServerLoad = async () => {
	const rows = await db
		.select({
			id: programs.id,
			shortName: programs.shortName,
			longName: programs.longName,
			siteCount: count(sitePrograms.siteId)
		})
		.from(programs)
		.leftJoin(sitePrograms, eq(sitePrograms.programId, programs.id))
		.groupBy(programs.id)
		.orderBy(asc(programs.shortName));
	return { programs: rows };
};

export const actions: Actions = {
	create: async ({ request }) => {
		const data = await request.formData();
		const shortName = (data.get('shortName') as string)?.trim();
		const longName = (data.get('longName') as string)?.trim();
		if (!shortName) return fail(400, { error: 'Short name is required' });
		if (!longName) return fail(400, { error: 'Long name is required' });

		const inserted = await db
			.insert(programs)
			.values({ shortName, longName })
			.onConflictDoNothing()
			.returning({ id: programs.id });
		if (inserted.length === 0) {
			return fail(400, { error: `A program named "${shortName}" already exists` });
		}

		redirect(303, '/maintenance/programs');
	}
};
