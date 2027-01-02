import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

// Regression: the en and sr pages were reachable only through the <select> of the language
// switcher, so crawlers that follow links never got from one language to another.
const DIST = new URL('../dist/', import.meta.url).pathname;
const SITE = 'https://alta.smolevich.com';

const files = (dir) =>
	readdirSync(dir, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? files(join(dir, e.name)) : [join(dir, e.name)]));

// <link> in head is not a link a crawler walks, so only <a> counts.
export function anchorPaths(html, from) {
	return [...html.matchAll(/<a\s[^>]*?(?<=\s)href="([^"]*)"/g)]
		.map(([, href]) => new URL(href.replaceAll('&amp;', '&'), SITE + from))
		.filter((url) => url.origin === SITE)
		.map((url) => url.pathname);
}

test('anchorPaths takes <a> and not <link>', () => {
	assert.deepEqual(anchorPaths('<link href="/en/"><a class="x" href="/sr/">x</a>', '/'), ['/sr/']);
});

test('every page of the sitemap is reached by plain links from the home page', { skip: !existsSync(DIST) && 'dist/ not built' }, () => {
	const pages = new Map(
		files(DIST)
			.filter((file) => file.endsWith('.html'))
			.map((file) => [`/${relative(DIST, file).replace(/index\.html$/, '')}`, file]),
	);
	// A link from a page nobody reaches does not count: a crawler never sees it.
	const linked = new Set();
	const queue = ['/'];
	for (const from of queue) {
		if (!pages.has(from)) continue;
		for (const path of anchorPaths(readFileSync(pages.get(from), 'utf8'), from)) {
			if (path === from || linked.has(path)) continue;
			linked.add(path);
			queue.push(path);
		}
	}
	const listed = [...readFileSync(join(DIST, 'sitemap-0.xml'), 'utf8').matchAll(/<loc>(.*?)<\/loc>/g)].map(([, loc]) => new URL(loc).pathname);
	assert.ok(listed.length > 0);
	assert.deepEqual(listed.filter((path) => !linked.has(path)), []);
});
