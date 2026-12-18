import { describe, expect, it } from 'vitest';

import { fmtCpu, fmtMemGib } from './runnerResources';

const GiB = 1024 ** 3;

describe('formatting', () => {
	it('formats cores and GiB', () => {
		expect(fmtCpu(3)).toBe('3');
		expect(fmtCpu(12)).toBe('12');
		expect(fmtMemGib(0)).toBe('0');
		expect(fmtMemGib(0.5 * GiB)).toBe('0.50');
		expect(fmtMemGib(12 * GiB)).toBe('12');
	});
});
