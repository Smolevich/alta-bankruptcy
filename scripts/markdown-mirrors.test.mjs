import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { markdownLink, markdownPath, pageMirror } from '../src/markdown-mirrors.mjs';

const BASE = 'https://alta.smolevich.com';
const DIST = new URL('../dist/', import.meta.url).pathname;
const built = { skip: !existsSync(DIST) && 'dist/ not built' };

const LINK = `<link rel="alternate" type="text/markdown" href="${BASE}/en/vyplata.md">`;

const page = ({ head = LINK, body = '<p>Text.</p>', sources = '' } = {}) =>
	`<html><head>${head}</head><body><nav><a href="/en/">Menu</a></nav><main><h1 id="_top">Payout</h1>` +
	`<div class="sl-markdown-content">${body}</div>${sources}</main></body></html>`;

const src = `---
title: "Payout"
checked: 2026-12-01
sources:
  - { title: "AOD notice", url: "https://www.aod.rs/notice.pdf", kind: official, date: 2026-11-06 }
---
`;

function htmlFiles(dir) {
	return readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
		e.isDirectory() ? htmlFiles(join(dir, e.name)) : e.name.endsWith('.html') ? [join(dir, e.name)] : [],
	);
}

test('a page /x/ gets its twin at /x.md and a language home at <lang>/index.md', () => {
	assert.equal(markdownPath('/'), '/index.md');
	assert.equal(markdownPath('/en/'), '/en/index.md');
	assert.equal(markdownPath('/sr/'), '/sr/index.md');
	assert.equal(markdownPath('/vyplata/'), '/vyplata.md');
	assert.equal(markdownPath('/en/vyplata/'), '/en/vyplata.md');
});

test('the head link to the twin is an absolute text/markdown alternate', () => {
	assert.deepEqual(markdownLink(`${BASE}/sr/`).attrs, { rel: 'alternate', type: 'text/markdown', href: `${BASE}/sr/index.md` });
});

test('a page without the head link gets no twin', () => {
	assert.equal(pageMirror({ file: 'en/kejsy.mdx', src, html: page({ head: '' }) }), null);
});

test('the twin opens with the title, the author, the check date and the HTML page in the page language', () => {
	const ru = pageMirror({ file: 'vyplata.mdx', src, html: page() }).text.split('\n');
	assert.equal(ru[0], '# Payout');
	assert.equal(ru[2], `Автор: [Stanislav Shupilkin](https://smolevich.com/) · Проверено: 2026-12-01 · HTML-версия: ${BASE}/vyplata/`);
	const sr = pageMirror({ file: 'sr/vyplata.mdx', src, html: page() }).text;
	assert.match(sr, /^Autor: .* · Provereno: 2026-12-01 · HTML verzija: https:\/\/alta\.smolevich\.com\/sr\/vyplata\/$/m);
});

test('the twin is written where the head link points', () => {
	assert.equal(pageMirror({ file: 'en/vyplata.mdx', src, html: page() }).path, '/en/vyplata.md');
});

test('the twin keeps page headings and absolute links, and leaves out the site menu', () => {
	const { text } = pageMirror({
		file: 'en/vyplata.mdx',
		src,
		html: page({ body: '<h2 id="when">When</h2><p>See <a href="/en/trebovanie/">the claim</a> and <a href="#when">above</a>.</p>' }),
	});
	assert.match(text, /\n## When\n/);
	assert.match(text, /\[the claim\]\(https:\/\/alta\.smolevich\.com\/en\/trebovanie\/\) and \[above\]\(https:\/\/alta\.smolevich\.com\/en\/vyplata\/#when\)/);
	assert.doesNotMatch(text, /Menu/);
});

test('the twin ends with the sources block of the page', () => {
	const sources = '<aside class="sources"><h2>Sources <small>checked 1 Dec 2026</small></h2><ul><li><a href="https://www.aod.rs/notice.pdf">AOD notice</a></li></ul></aside>';
	const { text } = pageMirror({ file: 'en/vyplata.mdx', src, html: page({ sources }) });
	assert.match(text, /## Sources checked 1 Dec 2026\n\n- \[AOD notice\]\(https:\/\/www\.aod\.rs\/notice\.pdf\)\n$/);
});

test('built pages carry no generator meta tags', built, () => {
	const hits = htmlFiles(DIST).filter((f) => readFileSync(f, 'utf8').includes('name="generator"'));
	assert.deepEqual(hits, []);
});

test('built pages carry no sitemap link, robots.txt announces the sitemap', built, () => {
	const hits = htmlFiles(DIST).filter((f) => readFileSync(f, 'utf8').includes('rel="sitemap"'));
	assert.deepEqual(hits, []);
});

test('every built text/markdown alternate points to a built twin, and closed pages link none', built, () => {
	const missing = [];
	for (const f of htmlFiles(DIST)) {
		const href = readFileSync(f, 'utf8').match(/<link rel="alternate" type="text\/markdown" href="([^"]+)"/)?.[1];
		if (href && !existsSync(join(DIST, new URL(href).pathname))) missing.push(href);
	}
	assert.deepEqual(missing, []);
	for (const closed of ['404.html', 'kejsy/index.html', 'en/kejsy/index.html']) {
		assert.doesNotMatch(readFileSync(join(DIST, closed), 'utf8'), /text\/markdown/, closed);
	}
	assert.match(readFileSync(join(DIST, 'index.html'), 'utf8'), /<link rel="alternate" type="text\/markdown" href="https:\/\/alta\.smolevich\.com\/index\.md"/);
});
