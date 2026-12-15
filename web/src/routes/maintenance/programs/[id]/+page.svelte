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
	<title>{data.program.shortName} | IDOT Wetlands Data</title>
</svelte:head>

<!-- Top bar -->
<div class="flex items-center justify-between mb-6">
	<a
		href="/maintenance/programs"
		class="text-sm font-sans font-semibold text-il-storm hover:text-il-blue transition-colors"
	>
		&larr; Programs
	</a>
	<Button onclick={() => (dialogOpen = true)} class="inline-flex items-center gap-2">Edit</Button>
</div>

<!-- Program detail card -->
<div class="border border-il-cloud rounded-lg shadow-sm bg-white overflow-hidden">
	<div class="px-6 py-4 bg-il-storm-95 border-b border-il-cloud">
		<h1 class="font-heading font-bold text-2xl text-il-blue">{data.program.shortName}</h1>
	</div>

	<dl class="grid grid-cols-2 gap-x-8 gap-y-5 px-6 py-5 font-sans">
		<div>
			<dt class="text-xs font-semibold text-il-storm uppercase tracking-wide mb-1">Short Name</dt>
			<dd class="text-il-storm-30">{data.program.shortName}</dd>
		</div>
		<div>
			<dt class="text-xs font-semibold text-il-storm uppercase tracking-wide mb-1">Long Name</dt>
			<dd class="text-il-storm-30">{data.program.longName}</dd>
		</div>
	</dl>
</div>

<!-- Sites table -->
<div class="mt-8">
	<h2 class="font-heading font-bold text-xl text-il-blue mb-4">Sites</h2>
	{#if data.sites.length === 0}
		<div class="border-2 border-il-cloud rounded p-10 text-center text-il-storm font-sans">
			No sites belong to this program.
		</div>
	{:else}
		<div class="border border-il-cloud rounded overflow-hidden shadow-sm">
			<table class="w-full text-sm font-sans">
				<TableHeader>
					<tr>
						<th class="text-left px-4 py-3 font-heading font-semibold tracking-wide">ISGS #</th>
						<th class="text-left px-4 py-3 font-heading font-semibold tracking-wide">ISGS Name</th>
					</tr>
				</TableHeader>
				<tbody>
					{#each data.sites as site (site.id)}
						<tr
							class="border-b border-il-cloud last:border-0 hover:bg-il-storm-95 transition-colors"
						>
							<td class="px-4 py-3 font-mono text-il-storm-30">{site.isgsNum ?? '—'}</td>
							<td class="px-4 py-3 font-semibold">
								<a href="/sites/{site.id}" class="text-il-blue hover:underline">
									{site.isgsName}
								</a>
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}
</div>

<!-- Edit dialog -->
<AppDialog bind:open={dialogOpen} title="Edit Program">
	<form
		method="POST"
		action="?/update"
		use:enhance={closeOnSuccess(() => (dialogOpen = false))}
		class="px-6 py-5 flex flex-col gap-4"
	>
		<TextField
			id="shortName"
			name="shortName"
			label="Short Name"
			required
			value={data.program.shortName}
		/>
		<TextField
			id="longName"
			name="longName"
			label="Long Name"
			required
			value={data.program.longName}
		/>

		{#if form?.error}
			<p class="text-sm font-sans text-il-orange" role="alert">{form.error}</p>
		{/if}

		<!-- Form actions -->
		<div class="flex items-center justify-end gap-3 pt-2 border-t border-il-cloud mt-1">
			<Button variant="secondary" onclick={() => (dialogOpen = false)}>Cancel</Button>
			<Button type="submit" class="px-5">Save Changes</Button>
		</div>
	</form>

	<!-- Delete form -->
	<div class="px-6 pb-5">
		<form method="POST" action="?/delete" use:enhance>
			<Button
				type="submit"
				variant="danger"
				onclick={(e) => {
					if (!confirm('Delete this program? This cannot be undone.')) e.preventDefault();
				}}
			>
				Delete Program
			</Button>
		</form>
	</div>
</AppDialog>
