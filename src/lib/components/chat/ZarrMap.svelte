<script lang="ts">
	import { onDestroy, onMount, getContext } from 'svelte';
	import { artifactFileUrl } from '$lib/apis/artifacts';
	import Spinner from '../common/Spinner.svelte';
	import Play from '../icons/Play.svelte';
	import Pause from '../icons/Pause.svelte';

	const i18n = getContext('i18n');

	export let chatId: string;
	export let path: string;

	// Light to dark blue, then purple for the heaviest values.
	const COLORMAP = ['#deebf7', '#c6dbef', '#9ecae1', '#6baed6', '#4292c6', '#2171b5', '#08519c', '#6a51a3', '#ae017e', '#f768a1'];
	const SPATIAL = /^(lat|lon|latitude|longitude|x|y)$/;
	const MS = { seconds: 1e3, minutes: 6e4, hours: 36e5, days: 864e5, nanoseconds: 1e-6, microseconds: 1e-3, milliseconds: 1 };
	const SPEEDS = [0.5, 1, 2, 4];

	let container: HTMLDivElement;
	let map: any, layer: any, ZarrLayerClass: any, zarr: any, store: any, root: any;
	let version: 2 | 3;
	// Data reads run while the basemap loads; only adding the layer waits for it.
	let loaded: Promise<unknown>;
	let arrays: Record<string, any> = {};
	let variables: string[] = [];
	let variable = '';
	let dims: { name: string; labels: string[] }[] = [];
	let index: Record<string, number> = {};
	let units = '';
	let clim: [number, number] = [0, 1];
	let bbox: number[] = [];
	let hover = '';
	let error = '';
	let loading = true;
	let speed = 1;
	let playing = false;
	let timer: ReturnType<typeof setTimeout>;
	let player: ReturnType<typeof setInterval>;

	const iconButton = 'p-1 rounded-md muted hover:text-gray-800 dark:hover:text-gray-200 hover:bg-tint';
	const headers = () => ({ Authorization: `Bearer ${localStorage.token}` });

	// CF times ("days since 2026-01-01") as dates, other coordinates as numbers with their units.
	const labelsFor = (values: number[], attrs: Record<string, any> = {}) => {
		const [, unit, since] = /^(\w+?)s?(?: since (.+))?$/.exec(attrs.units ?? '') ?? [];
		const scale = MS[`${unit}s` as keyof typeof MS];
		return values.map((n) => {
			if (scale && since) {
				const base = Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(since) ? since : `${since.replace(' ', 'T')}Z`);
				return new Date(base + n * scale).toISOString().slice(0, 16).replace('T', ' ');
			}
			return attrs.units ? `${n} ${attrs.units}` : String(n);
		});
	};

	// One store for this view and the layer, so the consolidated metadata (v3 or v2) is read once.
	const openStore = async () => {
		store = await zarr.extendStore(
			new zarr.FetchStore(artifactFileUrl(chatId, path), { overrides: { headers: headers() }, useSuffixRequest: true }),
			(s: any) => zarr.withMaybeConsolidatedMetadata(s, { format: ['v3', 'v2'] }),
			zarr.withRangeCoalescing
		);
		// Pin the format, so nothing after this probes for the other one.
		const group = (v: 2 | 3) =>
			zarr.open[`v${v}`](zarr.root(store), { kind: 'group' }).then((g: any) => ((version = v), g));
		const { multiscales } = (await group(3).catch(() => group(2))).attrs;
		// A multiscale store (zarr-conventions or ndpyramid) is read at its finest level; the layer picks levels.
		const level = multiscales?.layout?.[0]?.asset ?? multiscales?.[0]?.datasets?.[0]?.path;
		root = level ? zarr.root(store).resolve(level) : zarr.root(store);
		const names = arraysIn(root.path.replace(/\/$/, ''));
		// Arrays zarrita cannot read, such as strings, are left out.
		const opened = await Promise.all(
			names.map((n) => zarr.open[`v${version}`](root.resolve(n), { kind: 'array' }).catch(() => null))
		);
		arrays = Object.fromEntries(names.map((n, i) => [n, opened[i]]).filter(([, a]) => a));
	};

	// Names of the arrays directly in a group, from the consolidated listing (none without one).
	const arraysIn = (dir: string): string[] =>
		(store.contents?.() ?? [])
			.filter((c: any) => c.kind === 'array')
			.map((c: any) => `/${c.path}`.replace(/^\/+/, '/'))
			.filter((p: string) => p.slice(0, p.lastIndexOf('/')) === dir)
			.map((p: string) => p.slice(dir.length + 1));

	const isMap = (name: string) =>
		(arrays[name].dimensionNames ?? []).filter((d: string) => SPATIAL.test(d)).length === 2;
	const dimOf = (re: RegExp): string => arrays[variable].dimensionNames.find((d: string) => re.test(d));
	const values = async (name: string): Promise<number[]> => Array.from((await zarr.get(arrays[name])).data, Number);

	// [west, south, east, north]. 0–360 longitudes shift to centre on the data the way MapLibre wraps it.
	const boundsOf = (lat: number[], lon: number[]) => {
		const west = Math.min(...lon), east = Math.max(...lon);
		const shift = east > 180 && west >= 0 && east - west < 180 ? -360 : 0;
		return [west + shift, Math.min(...lat), east + shift, Math.max(...lat)];
	};

	const selector = () =>
		Object.fromEntries(dims.map((d) => [d.name, { selected: index[d.name], type: 'index' }]));

	// Colour range from the shown slice, read from the layer's own chunks: 2nd to 98th
	// percentile, from zero when nothing is negative.
	const climFor = async (): Promise<[number, number]> => {
		const [w, s, e, n] = bbox;
		const r = await layer.queryData(
			{ type: 'Polygon', coordinates: [[[w, s], [e, s], [e, n], [w, n], [w, s]]] },
			undefined,
			{ includeSpatialCoordinates: false }
		);
		const vals = Array.from((r?.[variable] ?? []) as number[]).filter(Number.isFinite).sort((a, b) => a - b);
		if (!vals.length) return [0, 1];
		const at = (q: number) => vals[Math.min(vals.length - 1, Math.floor(vals.length * q))];
		const lo = vals[0] >= 0 ? 0 : at(0.02);
		const hi = at(0.98) > lo ? at(0.98) : vals[vals.length - 1] || lo + 1;
		return [lo, +hi.toPrecision(2)];
	};

	const showVariable = async () => {
		loading = true;
		const arr = arrays[variable];
		units = arr.attrs.units ?? '';
		dims = [];
		for (const name of arr.dimensionNames.filter((d: string) => !SPATIAL.test(d))) {
			const coord = arrays[name]
				? await values(name)
				: Array.from({ length: arr.shape[arr.dimensionNames.indexOf(name)] }, (_, i) => i);
			dims.push({ name, labels: labelsFor(coord, arrays[name]?.attrs) });
			index[name] ??= 0;
		}
		const band = variable.replace(/[^A-Za-z0-9_]/g, '_');
		await loaded;
		if (layer) map.removeLayer(layer.id);
		layer = new ZarrLayerClass({
			id: `zarr-${Date.now()}`,
			store,
			zarrVersion: version,
			variable,
			colormap: COLORMAP,
			clim,
			opacity: 0, // shown once its colour range is known
			selector: selector(),
			// Values under 1% of a range starting at zero (dry ground) stay see-through.
			customFrag: `
				if (isnan(${band}) || (clim.x == 0.0 && ${band} < clim.y * 0.01)) { discard; }
				vec4 c = texture(colormap, vec2(clamp((${band} - clim.x) / (clim.y - clim.x), 0.0, 1.0), 0.5));
				fragColor = vec4(c.rgb * opacity, opacity);`,
			onLoadingStateChange: (s: any) => {
				loading = s.loading;
				if (s.error) error = String(s.error);
			}
		});
		map.addLayer(layer, map.getStyle().layers.find((l: any) => l.type === 'symbol')?.id);
		clim = await climFor();
		layer.setClim(clim);
		layer.setOpacity(0.85);
	};

	const showHover = async (e: any) => {
		const { lng, lat } = e.lngLat;
		const r = await layer?.queryData({ type: 'Point', coordinates: [lng, lat] }).catch(() => null);
		const v = r?.[variable]?.[0];
		hover = v == null ? '' : `${lat.toFixed(2)}, ${lng.toFixed(2)}: ${+v.toPrecision(4)} ${units}`;
	};

	const setIndex = (name: string, value: number) => {
		index[name] = value;
		clearTimeout(timer);
		timer = setTimeout(() => layer?.setSelector(selector()), 30);
	};

	// Playback steps the first slider and loops at its end.
	const played = () => dims.find((d) => d.labels.length > 1);
	const restart = () => {
		clearInterval(player);
		if (playing)
			player = setInterval(() => {
				const d = played();
				if (d) setIndex(d.name, (index[d.name] + 1) % d.labels.length);
			}, 600 / speed);
	};
	const togglePlay = () => {
		playing = !playing;
		restart();
	};
	const nextSpeed = () => {
		speed = SPEEDS[(SPEEDS.indexOf(speed) + 1) % SPEEDS.length];
		restart();
	};

	onMount(async () => {
		try {
			const [maplibre, zarrLayer, zarrita, worker] = await Promise.all([
				import('maplibre-gl'),
				import('@carbonplan/zarr-layer'),
				import('zarrita'),
				import('maplibre-gl/dist/maplibre-gl-worker.mjs?url'),
				import('maplibre-gl/dist/maplibre-gl.css')
			]);
			// Bundled, MapLibre would look for its worker beside the chunk that loaded it.
			maplibre.setWorkerUrl(worker.default);
			ZarrLayerClass = zarrLayer.ZarrLayer;
			zarr = zarrita;
			await openStore();
			variables = Object.keys(arrays).filter(isMap);
			if (!variables.length) throw new Error($i18n.t('No map variable in this store'));
			variable = variables[0];
			// TODO(zarr-map): self-host a basemap before this ships; MapLibre's demo tiles are for local demos.
			map = new maplibre.Map({ container, style: 'https://demotiles.maplibre.org/style.json', attributionControl: { compact: true } });
			map.on('mousemove', showHover);
			loaded = new Promise((r) => map.on('load', r));
			const [lat, lon] = await Promise.all([dimOf(/^(lat|latitude|y)$/), dimOf(/^(lon|longitude|x)$/)].map(values));
			bbox = boundsOf(lat, lon);
			map.fitBounds([bbox.slice(0, 2), bbox.slice(2)], { padding: 20, duration: 0 });
			await showVariable();
		} catch (e) {
			error = `${e instanceof Error ? e.message : e}`;
			loading = false;
		}
	});

	onDestroy(() => {
		clearTimeout(timer);
		clearInterval(player);
		map?.remove();
	});
</script>

<div class="relative h-full w-full overflow-hidden rounded border border-line">
	<!-- MapLibre makes its container position: relative, so it is sized by a wrapper. -->
	<div class="absolute inset-0"><div bind:this={container} class="h-full w-full"></div></div>
	<div class="absolute left-1.5 top-1.5 right-10 flex flex-col gap-1 rounded-lg bg-surface/90 px-2 py-1.5 text-xs shadow-sm max-w-sm">
		{#if error}
			<div class="text-red-600">{$i18n.t('Could not show this store on a map')}: {error}</div>
		{:else}
			<div class="flex items-center gap-1.5">
				{#if variables.length > 1}
					<select class="bg-transparent text-xs" bind:value={variable} on:change={showVariable}>
						{#each variables as v}<option value={v}>{v}</option>{/each}
					</select>
				{:else}
					<span class="font-medium">{variable}</span>
				{/if}
				<span class="text-muted">{units} · {clim[0]}–{clim[1]}</span>
				{#if loading}<Spinner className="size-3" />{/if}
			</div>
			{#each dims as d (d.name)}
				{#if d.labels.length > 1}
					<div class="flex items-center gap-1.5">
						{#if d === played()}
							<button
								type="button"
								class="shrink-0 {iconButton}"
								aria-label={playing ? $i18n.t('Pause') : $i18n.t('Play')}
								on:click={togglePlay}
							>
								<svelte:component this={playing ? Pause : Play} className="size-3.5" strokeWidth="2" />
							</button>
						{/if}
						<span class="text-muted shrink-0">{d.name}</span>
						<input
							type="range"
							class="flex-1 min-w-0"
							min="0"
							max={d.labels.length - 1}
							value={index[d.name]}
							on:input={(e) => setIndex(d.name, +e.currentTarget.value)}
						/>
						<span class="shrink-0 tabular-nums">{d.labels[index[d.name]]}</span>
						{#if d === played()}
							<button
								type="button"
								class="shrink-0 w-8 tabular-nums {iconButton}"
								aria-label={$i18n.t('Playback speed')}
								on:click={nextSpeed}
							>
								{speed}×
							</button>
						{/if}
					</div>
				{/if}
			{/each}
			{#if hover}<div class="text-muted tabular-nums">{hover}</div>{/if}
		{/if}
	</div>
</div>
