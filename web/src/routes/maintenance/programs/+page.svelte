<script lang="ts">
	import type { ActionData, PageData } from './$types';
	import { enhance } from '$app/forms';
	import { closeOnSuccess } from '$lib/forms';
	import AppDialog from '$lib/components/AppDialog.svelte';
	import Button from '$lib/components/Button.svelte';
	import TextField from '$lib/components/TextField.svelte';
	import TableHeader from '$lib/components/TableHeader.svelte';

	let { data, form }: { data: PageData; form: ActionData } = $props();

	let dialogOpen = $state(false);
</script>

<svelte:head>
	<title>Programs | IDOT Wetlands Data</title>
</svelte:head>

<!-- Header bar -->
<div class="flex items-center justify-between mb-6">
	<div class="flex items-center gap-3">
		<h1 class="font-heading font-bold text-3xl text-il-blue">Programs</h1>
		<span
			class="inline-flex items-center justify-center rounded-full bg-il-blue text-white text-xs font-semibold font-sans px-2.5 py-0.5 min-w-[1.5rem]"
		>
			{data.programs.length}
		</span>
	</div>
	<Button onclick={() => (dialogOpen = true)} class="inline-flex items-center gap-2">
		+ New Program
	</Button>
</div>

<!-- Programs table -->
{#if data.programs.length === 0}
	<div class="border-2 border-il-cloud rounded p-12 text-center text-il-storm font-sans">
		No programs yet. Click <strong>+ New Program</strong> to add one.
	</div>
{:else}
	<div class="border border-il-cloud rounded overflow-hidden shadow-sm">
		<table class="w-full text-sm font-sans">
			<TableHeader>
				<tr>
					<th class="text-left px-4 py-3 font-heading font-semibold tracking-wide">Short Name</th>
					<th class="text-left px-4 py-3 font-heading font-semibold tracking-wide">Long Name</th>
					<th class="text-left px-4 py-3 font-heading font-semibold tracking-wide">Sites</th>
				</tr>
			</TableHeader>
			<tbody>
				{#each data.programs as program (program.id)}
					<tr class="border-b border-il-cloud last:border-0 hover:bg-il-storm-95 transition-colors">
						<td class="px-4 py-3 font-semibold">
							<a href="/maintenance/programs/{program.id}" class="text-il-blue hover:underline">
								{program.shortName}
							</a>
						</td>
						<td class="px-4 py-3 text-il-storm-30">{program.longName}</td>
						<td class="px-4 py-3 text-il-storm">{program.siteCount}</td>
					</tr>
				{/each}
			</tbody>
		</table>
	</div>
{/if}

<!-- Create dialog -->
<AppDialog bind:open={dialogOpen} title="New Program">
	<form
		method="POST"
		action="?/create"
		use:enhance={closeOnSuccess(() => (dialogOpen = false))}
		class="px-6 py-5 flex flex-col gap-4"
	>
		<TextField id="shortName" name="shortName" label="Short Name" required />
		<TextField id="longName" name="longName" label="Long Name" required />

		{#if form?.error}
			<p class="text-sm font-sans text-il-orange" role="alert">{form.error}</p>
		{/if}

		<!-- Form actions -->
		<div class="flex items-center justify-end gap-3 pt-2 border-t border-il-cloud mt-1">
			<Button variant="secondary" onclick={() => (dialogOpen = false)}>Cancel</Button>
			<Button type="submit" class="px-5">Create Program</Button>
		</div>
	</form>
</AppDialog>
