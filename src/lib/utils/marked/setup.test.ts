import { readFileSync, readdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test } from 'vitest';
import { marked } from './setup';
import markedExtension from './extension';
import markedKatexExtension from './katex-extension';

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

const blockStart = (extension: any, name: string) =>
	extension.extensions.find((item: any) => item.name === name).start;

// marked asks every block extension for its next start before each paragraph. A
// search past the paragraph rescans the rest of the message every time: 4.7 s to
// parse a 7 MB reply.
test('block start searches stop at the end of the paragraph', () => {
	const katex = blockStart(markedKatexExtension(), 'blockKatex');
	const details = blockStart(markedExtension(), 'details');
	expect(katex('text\n$$\nx\n$$\n')).toBe(5);
	expect(katex('text\n\n$$\nx\n$$\n')).toBeUndefined();
	expect(details('text\n<details type="reasoning">\n')).toBe(5);
	expect(details('text\n\n<details type="reasoning">\n')).toBe(-1);
});

test('block math under a text line renders when other math follows later', () => {
	const types = marked
		.lexer('Intro\n$$\nx^2\n$$\nafter\n\nlater \\[ y \\] here\n')
		.map((token) => token.type);
	expect(types).toContain('blockKatex');
});
