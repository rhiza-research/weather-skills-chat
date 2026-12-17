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
	// A multiscale store (zarr-conventions or ndpyramid) is read at its finest level.
	const { multiscales } = group.attrs;
	const level = multiscales?.layout?.[0]?.asset ?? multiscales?.[0]?.datasets?.[0]?.path;
	const root = level ? zarr.root(store).resolve(level) : zarr.root(store);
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
	return { store, version: version as 2 | 3, arrays };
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
