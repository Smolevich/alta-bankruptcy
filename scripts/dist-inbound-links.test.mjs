import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fromHtml } from 'hast-util-from-html';
import { selectAll } from 'hast-util-select';

// Regression: the en and sr pages were reachable only through the <select> of the language
// switcher, so crawlers that follow links never got from one language to another.
const DIST = new URL('../dist/', import.meta.url).pathname;
const SITE = 'https://alta.smolevich.com';

const files = (dir) =>
	readdirSync(dir, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? files(join(dir, e.name)) : [join(dir, e.name)]));

// <link> in head is not a link a crawler walks, so only <a> counts.
export function anchorPaths(html, from) {
	return selectAll('a[href]', fromHtml(html))
		.map((a) => new URL(a.properties.href, SITE + from))
		.filter((url) => url.origin === SITE)
		.map((url) => url.pathname);
}

const LANGS = { ru: '', en: '/en', sr: '/sr' };
const TAGS = { ru: 'ru', en: 'en', sr: 'sr-Latn' };

/** Links to the translations the switcher of the page `from` must carry. */
export function expectedSwitches(from, exists) {
	const current = from.match(/^\/(en|sr)\//)?.[1] ?? 'ru';
	const bare = from.slice(LANGS[current].length);
	return Object.keys(LANGS)
		.filter((lang) => lang !== current && exists(LANGS[lang] + bare))
		.map((lang) => `${LANGS[lang]}${bare} hreflang=${TAGS[lang]} lang=${TAGS[lang]}`);
}

// Every instance (header, mobile menu) is checked on its own.
export function switcherProblems(html, expected) {
	const menus = selectAll('[data-lang-menu]', fromHtml(html));
	if (!menus.length) return ['no language switcher'];
	const want = [...expected].sort().join('; ');
	return menus.flatMap((menu) => {
		const got = selectAll('a', menu)
			.map(({ properties: p }) => `${p.href} hreflang=${[p.hrefLang].join()} lang=${p.lang}`)
			.sort()
			.join('; ');
		const problems = selectAll('li', menu).some((li) => !selectAll('a, span', li).length) ? ['empty item in the switcher'] : [];
		return got === want ? problems : [...problems, `links [${got}], expected [${want}]`];
	});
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

test('a page must carry links to its own translations with hreflang and lang', () => {
	const link = '<li><a href="/en/bank/" hreflang="en" lang="en">English</a></li>';
	const menu = (items) => `<details data-lang-menu><ul>${items}</ul></details>`;
	const expected = expectedSwitches('/bank/', (path) => path === '/en/bank/');
	assert.deepEqual(switcherProblems(menu(link), expected), []);
	assert.equal(switcherProblems('<a href="/en/bank/">x</a>', expected).length, 1);
	assert.equal(switcherProblems(menu(link.replace('hreflang="en"', 'hreflang="sr-Latn"')), expected).length, 1);
	assert.equal(switcherProblems(menu(`${link}<li></li>`), expected).length, 1);
});

test('the switcher of every built page links its translations', { skip: !existsSync(DIST) && 'dist/ not built' }, () => {
	const pages = new Map(
		files(DIST)
			.filter((file) => file.endsWith('.html'))
			.map((file) => [`/${relative(DIST, file).replace(/index\.html$/, '')}`, file]),
	);
	const problems = [...pages].flatMap(([path, file]) =>
		switcherProblems(readFileSync(file, 'utf8'), expectedSwitches(path, (other) => path !== '/404.html' && pages.has(other))).map(
			(problem) => `${path}: ${problem}`,
		),
	);
	assert.deepEqual(problems, []);
});
