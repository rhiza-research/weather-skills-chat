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
	const SPEEDS = [1, 2, 4, 0.5];
	const TIME = /time|date|month|day|hour|year|step|lead/i;

	let container: HTMLDivElement;
	let map: any, layer: any, ZarrLayerClass: any, util: typeof import('$lib/utils/zarrMap'), store: any;
	let version: 2 | 3;
	let coarse: ((name: string) => Promise<any>) | undefined;
	// A newer view or an unmount bumps `run` or `pointer`, so older async steps stop.
	let run = 0, pointer = 0;
	// Data reads run while the basemap loads; only adding the layer waits for it.
	let loaded: Promise<unknown>;
	let arrays: Record<string, any> = {};
	let variables: string[] = [];
	let variable = '';
	let dims: { name: string; size: number }[] = [];
	// Slider labels load after the layer starts; until then a slider shows its index.
	let labelers: Record<string, (i: number) => string> = {};
	let index: Record<string, number> = {};
	let units = '';
	let clim: [number, number] = [0, 1];
	let bbox: number[] = [];
	let hover = '';
	let error = '';
	let loading = true;
	let speed = 1;
	let playing = false;
	let animate = ''; // the dimension playback steps
	let timer: ReturnType<typeof setTimeout>;
	let player: ReturnType<typeof setInterval>;

	const iconButton = 'p-1 rounded-md muted hover:text-gray-800 dark:hover:text-gray-200 hover:bg-tint';
	const headers = () => ({ Authorization: `Bearer ${localStorage.token}` });

	const isMap = (name: string) =>
		(arrays[name].dimensionNames ?? []).filter((d: string) => SPATIAL.test(d)).length === 2;
	const dimOf = (re: RegExp): string => arrays[variable].dimensionNames.find((d: string) => re.test(d));

	const selector = () =>
		Object.fromEntries(dims.map((d) => [d.name, { selected: index[d.name], type: 'index' }]));

	// A pyramid's smallest level is a cheap overview; otherwise the layer's own chunks give the range.
	const climFor = async (): Promise<[number, number]> => {
		if (coarse) {
			const array = await coarse(variable);
			const pick = array.dimensionNames.map((d: string) => (SPATIAL.test(d) ? null : index[d]));
			return util.climOf(await util.valuesOf(array, pick));
		}
		const [w, s, e, n] = bbox;
		const r = await layer.queryData(
			{ type: 'Polygon', coordinates: [[[w, s], [e, s], [e, n], [w, n], [w, s]]] },
			undefined,
			{ includeSpatialCoordinates: false }
		);
		return util.climOf(r?.[variable] ?? []);
	};

	const loadLabels = async (name: string) => {
		const format = util.labelFor(arrays[name]?.attrs);
		const coord = await util.coordinates(arrays, name).catch(() => null);
		labelers = { ...labelers, [name]: (i) => format(coord ? coord[i] : i) };
	};

	const showVariable = async () => {
		const mine = ++run;
		loading = true;
		const arr = arrays[variable];
		units = arr.attrs.units ?? '';
		dims = arr.dimensionNames
			.map((name: string, i: number) => ({ name, size: arr.shape[i] }))
			.filter((d: { name: string }) => !SPATIAL.test(d.name));
		for (const { name } of dims) {
			index[name] ??= 0;
			loadLabels(name);
		}
		// The overview read does not need the layer, so it runs while the basemap loads.
		const range = coarse && climFor();
		await loaded;
		if (mine !== run) return;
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
			onLoadingStateChange: (s: any) => {
				loading = s.loading;
				if (s.error) error = String(s.error);
			}
		});
		map.addLayer(layer, map.getStyle().layers.find((l: any) => l.type === 'symbol')?.id);
		const lim = await (range ?? climFor());
		if (mine !== run) return;
		layer.setClim((clim = lim));
		layer.setOpacity(0.85);
	};

	const showHover = async (e: any) => {
		const { lng, lat } = e.lngLat;
		const mine = ++pointer;
		const r = await layer?.queryData({ type: 'Point', coordinates: [lng, lat] }).catch(() => null);
		if (mine !== pointer) return;
		const v = r?.[variable]?.[0];
		hover = v == null ? '' : `${lat.toFixed(2)}, ${lng.toFixed(2)}: ${+v.toPrecision(4)} ${units}`;
	};

	const setIndex = (name: string, value: number) => {
		index[name] = value;
		clearTimeout(timer);
		timer = setTimeout(() => layer?.setSelector(selector()), 30);
	};

	// Playback steps the chosen slider and loops at its end; it starts on a time-like one.
	$: sliders = dims.filter((d) => d.size > 1);
	$: if (!sliders.some((d) => d.name === animate))
		animate = (sliders.find((d) => TIME.test(d.name)) ?? sliders[0])?.name ?? '';
	$: label = (name: string, i: number) => (labelers[name] ?? String)(i);
	// Fixed width for the value column, so the sliders do not resize as the labels change.
	$: labelCh = Math.max(1, ...sliders.flatMap((d) => [0, d.size - 1].map((i) => label(d.name, i).length)));
	const restart = () => {
		clearInterval(player);
		if (playing)
			player = setInterval(() => {
				const d = dims.find((d) => d.name === animate);
				if (d) setIndex(d.name, (index[d.name] + 1) % d.size);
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
			const mine = run;
			const [maplibre, zarrLayer, zarrita, worker, zarrMap] = await Promise.all([
				import('maplibre-gl'),
				import('@carbonplan/zarr-layer'),
				import('zarrita'),
				import('maplibre-gl/dist/maplibre-gl-worker.mjs?url'),
				import('$lib/utils/zarrMap'),
				import('maplibre-gl/dist/maplibre-gl.css')
			]);
			// Bundled, MapLibre would look for its worker beside the chunk that loaded it.
			maplibre.setWorkerUrl(worker.default);
			ZarrLayerClass = zarrLayer.ZarrLayer;
			util = zarrMap;
			// One store for this view and the layer, so the consolidated metadata is read once.
			const source = new zarrita.FetchStore(artifactFileUrl(chatId, path), { overrides: { headers: headers() }, useSuffixRequest: true });
			({ store, version, arrays, coarse } = await util.openZarr(source));
			if (mine !== run) return;
			variables = Object.keys(arrays).filter(isMap);
			if (!variables.length) throw new Error($i18n.t('No map variable in this store'));
			variable = variables[0];
			// TODO(zarr-map): self-host a basemap before this ships; CARTO's hosted Positron style needs a license for commercial use.
			map = new maplibre.Map({ container, style: 'https://basemaps.cartocdn.com/gl/positron-gl-style/style.json', attributionControl: { compact: true } });
			map.on('mousemove', showHover);
			loaded = new Promise((r) => map.once('style.load', r));
			const [lat, lon] = await Promise.all([dimOf(/^(lat|latitude|y)$/), dimOf(/^(lon|longitude|x)$/)].map((n) => util.coordinates(arrays, n)));
			if (mine !== run) return;
			bbox = util.boundsOf(lat, lon);
			map.fitBounds([bbox.slice(0, 2), bbox.slice(2)], { padding: 20, duration: 0 });
			await showVariable();
		} catch (e) {
			error = `${e instanceof Error ? e.message : e}`;
			loading = false;
		}
	});

	onDestroy(() => {
		run++;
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
					<select class="field-select w-auto min-w-0 pr-6" bind:value={variable} on:change={showVariable}>
						{#each variables as v}<option value={v}>{v}</option>{/each}
					</select>
				{:else}
					<span class="font-medium">{variable}</span>
				{/if}
				<span class="text-muted">{units} · {clim[0]}–{clim[1]}</span>
				{#if loading}<Spinner className="size-3" />{/if}
			</div>
			{#if sliders.length}
				<div class="flex items-center gap-1.5">
					<button
						type="button"
						class="shrink-0 size-6 flex items-center justify-center {iconButton}"
						aria-label={playing ? $i18n.t('Pause') : $i18n.t('Play')}
						on:click={togglePlay}
					>
						<svelte:component this={playing ? Pause : Play} className="size-3.5" strokeWidth="2" />
					</button>
					<button
						type="button"
						class="shrink-0 w-9 h-6 whitespace-nowrap tabular-nums {iconButton}"
						aria-label={$i18n.t('Playback speed')}
						on:click={nextSpeed}
					>
						{speed}×
					</button>
					{#if sliders.length > 1}
						<select class="field-select w-auto min-w-0 pr-6" aria-label={$i18n.t('Play')} bind:value={animate}>
							{#each sliders as d}<option value={d.name}>{d.name}</option>{/each}
						</select>
					{/if}
				</div>
			{/if}
			<div
				class="grid items-center gap-x-1.5 gap-y-1"
				style="grid-template-columns: auto minmax(0, 1fr) {labelCh}ch"
			>
				{#each sliders as d (d.name)}
					<span class="text-muted">{d.name}</span>
					<input
						type="range"
						class="min-w-0"
						min="0"
						max={d.size - 1}
						value={index[d.name]}
						on:input={(e) => setIndex(d.name, +e.currentTarget.value)}
					/>
					<span class="tabular-nums">{label(d.name, index[d.name])}</span>
				{/each}
			</div>
			{#if hover}<div class="text-muted tabular-nums">{hover}</div>{/if}
		{/if}
	</div>
</div>
