import { readFileSync, readdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test } from 'vitest';
import { marked } from './setup';

const here = dirname(fileURLToPath(import.meta.url));
const src = resolve(here, '../../..');

test('setup registers the chat extensions', () => {
	const tokens = marked.lexer('<details type="tool_calls" done="true">\n<summary>s</summary>\n</details>\n');
	expect(tokens[0].type).toBe('details');
	expect(marked.lexer('\\[\nx^2\n\\]')[0].type).toBe('blockKatex');
});

// A marked.use() in a component runs once per mounted instance: opening one chat
// with 20 messages made every later parse 20 times slower, and it kept growing.
test('only setup.ts calls marked.use()', () => {
	const callers = (readdirSync(src, { recursive: true }) as string[])
		.filter((file) => /\.(svelte|ts|js)$/.test(file) && !file.endsWith('.test.ts'))
		.filter((file) => readFileSync(join(src, file), 'utf8').includes('marked.use('));
	expect(callers).toEqual(['lib/utils/marked/setup.ts']);
});
