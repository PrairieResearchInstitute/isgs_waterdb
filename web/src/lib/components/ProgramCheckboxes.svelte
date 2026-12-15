<script lang="ts">
	interface Program {
		id: number;
		shortName: string;
		longName: string;
	}

	interface Props {
		programs: Program[];
		checked: number[];
		class?: string;
	}

	let { programs, checked, class: className = '' }: Props = $props();
</script>

<fieldset class="flex flex-col gap-1 {className}">
	<legend class="text-xs font-semibold font-sans text-il-storm uppercase tracking-wide mb-1">
		Programs
	</legend>
	<div class="flex flex-wrap gap-x-6 gap-y-2">
		{#each programs as p (p.id)}
			<label class="inline-flex items-center gap-2 text-sm font-sans text-il-storm-30">
				<input
					type="checkbox"
					name="programIds"
					value={p.id}
					checked={checked.includes(p.id)}
					class="accent-il-blue"
				/>
				<span title={p.longName}>{p.shortName}</span>
			</label>
		{/each}
	</div>
</fieldset>
