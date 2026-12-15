import { db } from '$lib/server/db';
import { programs, sitePrograms, sites } from '$lib/server/schema';
import { PROGRAM_COOKIE, selectedProgramId } from '$lib/server/programs';
import { and, asc, count, eq, ne } from 'drizzle-orm';
import { error, fail, redirect } from '@sveltejs/kit';
import type { PageServerLoad, Actions } from './$types';

function programIdParam(raw: string): number {
	const id = parseInt(raw);
	if (isNaN(id)) error(404, 'Program not found');
	return id;
}

export const load: PageServerLoad = async ({ params }) => {
	const id = programIdParam(params.id);
	const [[program], memberSites] = await Promise.all([
		db.select().from(programs).where(eq(programs.id, id)).limit(1),
		db
			.select({ id: sites.id, isgsNum: sites.isgsNum, isgsName: sites.isgsName })
			.from(sitePrograms)
			.innerJoin(sites, eq(sitePrograms.siteId, sites.id))
			.where(eq(sitePrograms.programId, id))
			.orderBy(asc(sites.isgsName))
	]);
	if (!program) error(404, 'Program not found');
	return { program, sites: memberSites };
};

export const actions: Actions = {
	update: async ({ request, params }) => {
		const id = programIdParam(params.id);
		const data = await request.formData();
		const shortName = (data.get('shortName') as string)?.trim();
		const longName = (data.get('longName') as string)?.trim();
		if (!shortName) return fail(400, { error: 'Short name is required' });
		if (!longName) return fail(400, { error: 'Long name is required' });

		const [clash] = await db
			.select({ id: programs.id })
			.from(programs)
			.where(and(eq(programs.shortName, shortName), ne(programs.id, id)))
			.limit(1);
		if (clash) return fail(400, { error: `A program named "${shortName}" already exists` });

		await db.update(programs).set({ shortName, longName }).where(eq(programs.id, id));
		redirect(303, `/maintenance/programs/${id}`);
	},

	delete: async ({ params, cookies }) => {
		const id = programIdParam(params.id);
		const [{ n }] = await db
			.select({ n: count() })
			.from(sitePrograms)
			.where(eq(sitePrograms.programId, id));
		if (n > 0) {
			return fail(400, {
				error: `This program still has ${n} site${n === 1 ? '' : 's'}; remove them from it first.`
			});
		}
		// Sites ingested from the program's Access database record it as their source.
		const [{ n: ingested }] = await db
			.select({ n: count() })
			.from(sites)
			.where(eq(sites.legacyProgramId, id));
		if (ingested > 0) {
			return fail(400, {
				error: `${ingested} site${ingested === 1 ? ' was' : 's were'} ingested from this program's Access database; clear them with db:ingest first.`
			});
		}

		await db.delete(programs).where(eq(programs.id, id));
		if (selectedProgramId(cookies) === id) cookies.delete(PROGRAM_COOKIE, { path: '/' });
		redirect(303, '/maintenance/programs');
	}
};
