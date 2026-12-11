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

	let container: HTMLDivElement;
	let map: any, layer: any, zarr: any, root: any;
	// Data reads run while the basemap loads; only adding the layer waits for it.
	let loaded: Promise<unknown>;
	let meta: Record<string, any> = {};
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

	const iconButton = 'p-1 rounded-md muted hover:text-gray-800 dark:hover:text-gray-200 hover:bg-tint';
	const headers = () => ({ Authorization: `Bearer ${localStorage.token}` });

	// CF times ("days since 2026-01-01") as dates, other coordinates as numbers with their units.
	const labelsFor = (values: ArrayLike<number | bigint>, attrs: Record<string, any> = {}) => {
		const [, unit, since] = /^(\w+?)s?(?: since (.+))?$/.exec(attrs.units ?? '') ?? [];
		const scale = MS[`${unit}s` as keyof typeof MS];
		return Array.from(values, (v) => {
			const n = Number(v);
			if (scale && since) {
				const base = Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(since) ? since : `${since.replace(' ', 'T')}Z`);
				return new Date(base + n * scale).toISOString().slice(0, 16).replace('T', ' ');
			}
			return attrs.units ? `${n} ${attrs.units}` : String(n);
		});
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
		const attrs = meta[variable];
		units = attrs.attributes?.units ?? '';
		dims = [];
		for (const name of attrs.dimension_names.filter((d: string) => !SPATIAL.test(d))) {
			const coord = meta[name]
				? (await zarr.get(await zarr.open.v3(root.resolve(name), { kind: 'array' }))).data
				: Array.from({ length: attrs.shape[attrs.dimension_names.indexOf(name)] }, (_, i) => i);
			dims.push({ name, labels: labelsFor(coord, meta[name]?.attributes) });
			index[name] ??= 0;
		}
		const band = variable.replace(/[^A-Za-z0-9_]/g, '_');
		await loaded;
		if (layer) map.removeLayer(layer.id);
		layer = new ZarrLayerClass({
			id: `zarr-${Date.now()}`,
			source: artifactFileUrl(chatId, path),
			zarrVersion: 3,
			transformRequest: (url: string) => ({ url, headers: headers() }),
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

	let ZarrLayerClass: any;
	let timer: ReturnType<typeof setTimeout>;
	const setIndex = (name: string, value: number) => {
		index[name] = value;
		clearTimeout(timer);
		timer = setTimeout(() => layer?.setSelector(selector()), 30);
	};

	// Playback steps the first slider and loops at its end.
	const SPEEDS = [0.5, 1, 2, 4];
	let speed = 1;
	let playing = false;
	let player: ReturnType<typeof setInterval>;
	const played = () => dims.find((d) => d.labels.length > 1);
	const restart = () => {
		clearInterval(player);
		if (playing)
			player = setInterval(() => {
				const d = played();
				if (d) setIndex(d.name, (index[d.name] + 1) % d.labels.length);
			}, 600 / speed);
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
			const url = artifactFileUrl(chatId, path);
			root = zarr.root(new zarr.FetchStore(url, { overrides: { headers: headers() } }));
			const res = await fetch(`${url}/zarr.json`, { headers: headers() });
			if (!res.ok) throw new Error(`${res.status}`);
			const rootMeta = await res.json();
			meta = rootMeta.consolidated_metadata?.metadata ?? {};
			// A multiscale store: read names and coordinates from its finest level; the layer picks levels.
			const level = rootMeta.attributes?.multiscales?.layout?.[0]?.asset;
			if (level) {
				root = root.resolve(level);
				meta = Object.fromEntries(
					Object.entries(meta)
						.filter(([k]) => k.startsWith(`${level}/`))
						.map(([k, v]) => [k.slice(level.length + 1), v])
				);
			}
			variables = Object.keys(meta).filter((k) => {
				const d = meta[k].dimension_names ?? [];
				return meta[k].node_type === 'array' && d.filter((n: string) => SPATIAL.test(n)).length === 2;
			});
			if (!variables.length) throw new Error($i18n.t('No map variable in this store'));
			variable = variables[0];
			// TODO(zarr-map): self-host a basemap before this ships; MapLibre's demo tiles are for local demos.
			map = new maplibre.Map({ container, style: 'https://demotiles.maplibre.org/style.json', attributionControl: { compact: true } });
			map.on('mousemove', async (e: any) => {
				const r = await layer?.queryData({ type: 'Point', coordinates: [e.lngLat.lng, e.lngLat.lat] }).catch(() => null);
				const v = r?.[variable]?.[0];
				hover = v == null ? '' : `${e.lngLat.lat.toFixed(2)}, ${e.lngLat.lng.toFixed(2)}: ${+v.toPrecision(4)} ${units}`;
			});
			loaded = new Promise((r) => map.on('load', r));
			const lat = meta[variable].dimension_names.find((d: string) => /^(lat|latitude|y)$/.test(d));
			const lon = meta[variable].dimension_names.find((d: string) => /^(lon|longitude|x)$/.test(d));
			const [la, lo] = await Promise.all(
				[lat, lon].map(async (d) => Array.from((await zarr.get(await zarr.open.v3(root.resolve(d), { kind: 'array' }))).data as ArrayLike<number>, Number))
			);
			const west = Math.min(...lo), east = Math.max(...lo);
			// 0–360 longitudes: centre on the data the way MapLibre wraps it.
			const shift = east > 180 && west >= 0 && east - west < 180 ? -360 : 0;
			bbox = [west + shift, Math.min(...la), east + shift, Math.max(...la)];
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
								on:click={() => ((playing = !playing), restart())}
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
								on:click={() => ((speed = SPEEDS[(SPEEDS.indexOf(speed) + 1) % SPEEDS.length]), restart())}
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
