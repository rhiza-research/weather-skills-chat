import { marked } from 'marked';
import markedExtension from './extension';
import markedKatexExtension from './katex-extension';

// marked is one shared object and use() appends. Registering in a component or a
// function adds another copy on every mount or call, and each parse runs them all.
marked.use(markedKatexExtension());
marked.use(markedExtension());

export { marked };
