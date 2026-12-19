import * as zarr from 'zarrita';

// Opens a store and lists the arrays of its finest level from the consolidated metadata.
export const openZarr = async (source: any) => {
	const store: any = await zarr.extendStore(
		source,
		(s: any) => zarr.withMaybeConsolidatedMetadata(s, { format: ['v3', 'v2'] }),
		zarr.withRangeCoalescing
	);
	const open = zarr.open as any;
	let version = 3;
	let group;
	try {
		group = await open.v3(zarr.root(store), { kind: 'group' });
	} catch (e) {
		if (!(e instanceof zarr.NotFoundError)) throw e;
		[version, group] = [2, await open.v2(zarr.root(store), { kind: 'group' })];
	}
	// After the group opens, so unreadable metadata is reported as that.
	if (!store.contents)
		throw new Error('This store has no consolidated metadata to list its arrays from');
	// Every level of a multiscale store holds the same arrays, so the first names them.
	const { multiscales } = group.attrs;
	const levels: string[] =
		multiscales?.layout?.map((l: any) => l.asset) ??
		multiscales?.[0]?.datasets?.map((d: any) => d.path) ??
		[];
	const root = levels.length ? zarr.root(store).resolve(levels[0]) : zarr.root(store);
	const dir = root.path === '/' ? '' : root.path;
	const names = store
		.contents()
		.filter((c: any) => c.kind === 'array' && c.path.slice(0, c.path.lastIndexOf('/')) === dir)
		.map((c: any) => c.path.slice(dir.length + 1));
	// Arrays zarrita cannot read, such as strings, are left out.
	const opened = await Promise.all(
		names.map((n: string) =>
			open[`v${version}`](root.resolve(n), { kind: 'array' }).catch(() => null)
		)
	);
	const arrays = Object.fromEntries(
		names.map((n: string, i: number) => [n, opened[i]]).filter(([, a]: any) => a)
	);
	// A variable at its smallest level. Pyramids order levels either way, so compare sizes.
	const size = (a: any) => a.shape.reduce((n: number, d: number) => n * d, 1);
	const coarse =
		levels.length > 1
			? async (name: string) => {
					const all = await Promise.all(
						levels.map((l) =>
							open[`v${version}`](zarr.root(store).resolve(l).resolve(name), { kind: 'array' })
						)
					);
					return all.reduce((a, b) => (size(b) < size(a) ? b : a));
				}
			: undefined;
	return { store, version: version as 2 | 3, arrays, coarse };
};

export const coordinates = async (arrays: Record<string, any>, name: string): Promise<any[]> => {
	if (!arrays[name]) throw new Error(`${name} has no coordinates`);
	return Array.from((await zarr.get(arrays[name])).data as ArrayLike<any>, (v) =>
		typeof v === 'string' ? v : Number(v)
	);
};

// [west, south, east, north], from axes that run one way.
export const boundsOf = (lat: number[], lon: number[]) => {
	let [west, east] = [lon[0], lon.at(-1)!].sort((a, b) => a - b);
	let [south, north] = [lat[0], lat.at(-1)!].sort((a, b) => a - b);
	// Web Mercator stores (ndpyramid) give x and y in metres.
	if (Math.max(-south, north) > 90) {
		const deg = 180 / Math.PI,
			R = 6378137;
		[west, east] = [west, east].map((x) => (x / R) * deg);
		[south, north] = [south, north].map((y) => Math.atan(Math.sinh(y / R)) * deg);
	}
	// 0–360 longitudes: a region moves west of the antimeridian, a global grid spans the world.
	if (east > 180 && west >= 0)
		[west, east] = east - west < 180 ? [west - 360, east - 360] : [-180, 180];
	return [west, south, east, north];
};

// 2nd to 98th percentile, to 3 significant digits.
export const climOf = (values: ArrayLike<number>): [number, number] => {
	const vals = Array.from(values)
		.filter(Number.isFinite)
		.sort((a, b) => a - b);
	if (!vals.length) return [0, 1];
	const at = (q: number) => vals[Math.min(vals.length - 1, Math.floor(vals.length * q))];
	const lo = at(0.02);
	const hi = at(0.98) > lo ? at(0.98) : vals[vals.length - 1] || lo + 1;
	return [lo, hi].map((v) => +v.toPrecision(3)) as [number, number];
};

// Values of a selection with scale, offset and fill value applied.
export const valuesOf = async (array: any, selection: (number | null)[]) => {
	const { scale_factor = 1, add_offset = 0 } = array.attrs;
	const { data } = await zarr.get(array, selection);
	return Array.from(data as ArrayLike<number>, (v) =>
		v === array.fillValue ? NaN : v * scale_factor + add_offset
	);
};

const MS = {
	seconds: 1e3,
	minutes: 6e4,
	hours: 36e5,
	days: 864e5,
	nanoseconds: 1e-6,
	microseconds: 1e-3,
	milliseconds: 1
};

// CF times ("days since 2026-01-01") as dates, other coordinates with their units.
export const labelFor = (attrs: Record<string, any> = {}) => {
	const [, unit, since] = /^(\w+?)s?(?: since (.+))?$/.exec(attrs.units ?? '') ?? [];
	const scale = MS[`${unit}s` as keyof typeof MS];
	return (n: any) => {
		if (scale && since) {
			const base = Date.parse(
				/[zZ]|[+-]\d\d:?\d\d$/.test(since) ? since : `${since.replace(' ', 'T')}Z`
			);
			return new Date(base + n * scale).toISOString().slice(0, 16).replace('T', ' ');
		}
		return attrs.units ? `${n} ${attrs.units}` : String(n);
	};
};
