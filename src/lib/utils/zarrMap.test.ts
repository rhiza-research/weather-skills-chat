import { describe, expect, it } from 'vitest';
import * as zarr from 'zarrita';
import { boundsOf, climOf, coordinates, labelFor, openZarr } from './zarrMap';

const json = (o: object) => new TextEncoder().encode(JSON.stringify(o));
const array3 = (dims: string[]) => ({
	zarr_format: 3,
	node_type: 'array',
	shape: dims.map(() => 2),
	data_type: 'float32',
	chunk_grid: {
		name: 'regular',
		configuration: { chunk_shape: dims.map(() => 2) }
	},
	chunk_key_encoding: { name: 'default', configuration: { separator: '/' } },
	fill_value: 0,
	codecs: [{ name: 'bytes', configuration: { endian: 'little' } }],
	dimension_names: dims,
	attributes: {}
});

const readable = (files: Map<string, Uint8Array>) => ({
	get: async (key: string) => files.get(key),
	getRange: async () => undefined
});

// A v3 store of arrays with (or without) consolidated metadata at the root.
const v3 = (arrays: Record<string, string[]>, consolidated = true) => {
	const entries: [string, Uint8Array][] = Object.entries(arrays).map(([n, d]) => [
		`/${n}/zarr.json`,
		json(array3(d))
	]);
	const metadata = Object.fromEntries(Object.entries(arrays).map(([n, d]) => [n, array3(d)]));
	return readable(
		new Map([
			[
				'/zarr.json',
				json({
					zarr_format: 3,
					node_type: 'group',
					attributes: {},
					...(consolidated && {
						consolidated_metadata: {
							kind: 'inline',
							must_understand: false,
							metadata
						}
					})
				})
			],
			...entries
		])
	);
};

describe('openZarr', () => {
	it('lists the arrays of a consolidated v3 store', async () => {
		const { version, arrays } = await openZarr(
			v3({ t2m: ['lat', 'lon'], lat: ['lat'], lon: ['lon'] })
		);
		expect(version).toBe(3);
		expect(Object.keys(arrays).sort()).toEqual(['lat', 'lon', 't2m']);
	});

	it('says a store without consolidated metadata has none, not that it has no map variable', async () => {
		await expect(openZarr(v3({ t2m: ['lat', 'lon'] }, false))).rejects.toThrow(/consolidated/i);
	});

	it('shows malformed v3 metadata, not the v2 fallback error', async () => {
		await expect(
			openZarr(readable(new Map([['/zarr.json', new TextEncoder().encode('not json{')]])))
		).rejects.toThrow(/JSON/);
	});

	it('reads a v2 store', async () => {
		const files = new Map([
			['/.zgroup', json({ zarr_format: 2 })],
			['/.zattrs', json({})],
			[
				'/t2m/.zarray',
				json({
					zarr_format: 2,
					shape: [2],
					chunks: [2],
					dtype: '<f4',
					compressor: null,
					fill_value: 0,
					order: 'C',
					filters: null
				})
			],
			['/t2m/.zattrs', json({ _ARRAY_DIMENSIONS: ['lat'] })],
			[
				'/.zmetadata',
				json({
					zarr_consolidated_format: 1,
					metadata: {
						'.zgroup': { zarr_format: 2 },
						'.zattrs': {},
						't2m/.zarray': {
							zarr_format: 2,
							shape: [2],
							chunks: [2],
							dtype: '<f4',
							compressor: null,
							fill_value: 0,
							order: 'C',
							filters: null
						},
						't2m/.zattrs': { _ARRAY_DIMENSIONS: ['lat'] }
					}
				})
			]
		]);
		const { version, arrays } = await openZarr(readable(files));
		expect(version).toBe(2);
		expect(arrays.t2m.dimensionNames).toEqual(['lat']);
	});

	it('reads the finest level of a multiscale store', async () => {
		const levels = {
			'0': { zarr_format: 3, node_type: 'group', attributes: {} }
		};
		const metadata = {
			...levels,
			'0/t2m': array3(['lat']),
			'1/t2m': array3(['lat'])
		};
		const root = {
			zarr_format: 3,
			node_type: 'group',
			attributes: {
				multiscales: [{ datasets: [{ path: '0' }, { path: '1' }] }]
			},
			consolidated_metadata: {
				kind: 'inline',
				must_understand: false,
				metadata
			}
		};
		const { arrays } = await openZarr(readable(new Map([['/zarr.json', json(root)]])));
		expect(Object.keys(arrays)).toEqual(['t2m']);
	});
});

describe('coordinates', () => {
	it('names the missing coordinate array of a dimension', async () => {
		await expect(coordinates({}, 'lat')).rejects.toThrow('lat');
	});
});

describe('boundsOf', () => {
	it('shifts 0–360 longitudes', () => {
		expect(boundsOf([-10, 10], [350, 370])).toEqual([-10, -10, 10, 10]);
	});

	it('keeps a global 0–360 grid whole instead of centring it on the Pacific', () => {
		expect(boundsOf([-90, 90], [0, 359.75])).toEqual([-180, -90, 180, 90]);
	});

	it('converts Web Mercator metres to degrees', () => {
		const [west, south, east, north] = boundsOf(
			[-20037508.34, 20037508.34],
			[-20037508.34, 20037508.34]
		);
		expect(west).toBeCloseTo(-180, 3);
		expect(east).toBeCloseTo(180, 3);
		expect(north).toBeCloseTo(85.0511, 3);
		expect(south).toBeCloseTo(-85.0511, 3);
	});

	it('handles axes too long to spread into Math.min', () => {
		const lon = Array.from({ length: 500_000 }, (_, i) => -180 + i / 1000);
		expect(boundsOf([0, 1], lon)).toEqual([-180, 0, lon[lon.length - 1], 1]);
	});
});

describe('labelFor', () => {
	it('shows CF times as dates', () => {
		expect(labelFor({ units: 'hours since 1959-01-01' })(36)).toBe('1959-01-02 12:00');
		expect(labelFor({ units: 'days since 2026-01-01 06:00:00' })(1)).toBe('2026-01-02 06:00');
	});

	it('shows other coordinates with their units', () => {
		expect(labelFor({ units: 'hPa' })(500)).toBe('500 hPa');
		expect(labelFor()(3)).toBe('3');
	});
});

describe('climOf', () => {
	it('starts at the data, not at zero, for values far from zero such as pressure', () => {
		const pressure = Array.from({ length: 1000 }, (_, i) => 95000 + i * 10);
		const [lo, hi] = climOf(pressure);
		expect(lo).toBeGreaterThan(95000);
		expect(hi).toBeLessThanOrEqual(105000);
	});

	it('starts at zero when many values are zero, as with rain', () => {
		const rain = [...Array(500).fill(0), ...Array.from({ length: 500 }, (_, i) => i / 10)];
		expect(climOf(rain)[0]).toBe(0);
	});

	it('rounds both ends', () => {
		expect(climOf([-8.79704761505127, 1, 2, 3, 38.123456])).toEqual([-8.8, 38.1]);
	});
});
