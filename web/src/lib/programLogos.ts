// Program logos live in src/lib/assets/programs/, named after the program's short name
// (e.g. IDOT.png, Tollway.jpg). Matching ignores case. Vite bundles each file and gives it a
// hashed URL, so a replaced logo is never served stale from the browser cache.
const files = import.meta.glob<string>('./assets/programs/*.{png,jpg,jpeg}', {
	eager: true,
	query: '?url',
	import: 'default'
});

const logoByName = new Map(
	Object.entries(files).map(([path, url]) => [
		path
			.split('/')
			.pop()!
			.replace(/\.(png|jpe?g)$/i, '')
			.toLowerCase(),
		url
	])
);

/** URL of the program's logo, or undefined if there is no file for it. */
export function programLogoUrl(shortName: string): string | undefined {
	return logoByName.get(shortName.toLowerCase());
}
