import { test } from 'node:test';
import assert from 'node:assert/strict';
import { commonBlocks, dedupeBlocks, languagePaths, pageEntry, pageMarkdown, pageSection } from '../src/llms.mjs';

const BASE = 'https://alta.smolevich.com';

const page = (body) =>
	`<html><body><main><h1>Title</h1><div class="sl-markdown-content">${body}</div><footer>Footer</footer></main></body></html>`;

const src = (extraHead = '') => `---
title: "Payout"
checked: 2026-12-01
sources:
  - { title: "AOD notice", url: "https://www.aod.rs/notice.pdf", kind: official, date: 2026-11-06, copy: "/docs/notice.pdf" }
${extraHead}---
`;

const NOINDEX_HEAD = 'head:\n  - { tag: meta, attrs: { name: robots, content: "noindex, follow" } }\n';

test('every page links its versions in the other languages, home included', () => {
	assert.deepEqual(languagePaths('/en/'), { ru: '/', en: '/en/', sr: '/sr/' });
	assert.deepEqual(languagePaths('/'), { ru: '/', en: '/en/', sr: '/sr/' });
	assert.deepEqual(languagePaths('/sr/vyplata/'), { ru: '/vyplata/', en: '/en/vyplata/', sr: '/sr/vyplata/' });
	assert.deepEqual(languagePaths('/en/vyplata/'), { ru: '/vyplata/', en: '/en/vyplata/', sr: '/sr/vyplata/' });
});

test('a page section keeps the source URL, the check date and the official sources', () => {
	const section = pageSection(
		pageEntry({ file: 'en/vyplata.mdx', src: src(), html: page('<p>Text.</p>'), indexable: new Set([`${BASE}/en/vyplata/`]) }),
	);
	assert.match(section, /^## Payout\n/);
	assert.match(section, /Source: https:\/\/alta\.smolevich\.com\/en\/vyplata\//);
	assert.match(section, /Last checked: 2026-12-01/);
	assert.match(section, /\[Russian\]\(https:\/\/alta\.smolevich\.com\/vyplata\/\) · \[Serbian\]\(https:\/\/alta\.smolevich\.com\/sr\/vyplata\/\)/);
	assert.match(section, /- \[AOD notice\]\(https:\/\/www\.aod\.rs\/notice\.pdf\) \(official, 2026-11-06; copy: https:\/\/alta\.smolevich\.com\/docs\/notice\.pdf\)/);
});

test('a Russian page links English and Serbian, a Serbian page links Russian and English', () => {
	const ru = pageSection(pageEntry({ file: 'vyplata.mdx', src: src(), html: page('<p>Текст.</p>'), indexable: new Set([`${BASE}/vyplata/`]) }));
	assert.match(ru, /Other languages: \[English\]\(https:\/\/alta\.smolevich\.com\/en\/vyplata\/\) · \[Serbian\]\(https:\/\/alta\.smolevich\.com\/sr\/vyplata\/\)/);
	const sr = pageSection(pageEntry({ file: 'sr/vyplata.mdx', src: src(), html: page('<p>Tekst.</p>'), indexable: new Set([`${BASE}/sr/vyplata/`]) }));
	assert.match(sr, /Other languages: \[Russian\]\(https:\/\/alta\.smolevich\.com\/vyplata\/\) · \[English\]\(https:\/\/alta\.smolevich\.com\/en\/vyplata\/\)/);
});

test('pages with robots noindex are left out of llms-full.txt', () => {
	const section = pageEntry({
		file: 'en/kejsy.mdx',
		src: src(NOINDEX_HEAD),
		html: page('<p>Case.</p>'),
		indexable: new Set([`${BASE}/en/kejsy/`]),
	});
	assert.equal(section, null);
});

test('pages missing from the sitemap are left out of llms-full.txt', () => {
	const section = pageEntry({ file: 'en/vyplata.mdx', src: src(), html: page('<p>Text.</p>'), indexable: new Set() });
	assert.equal(section, null);
});

test('page text keeps links absolute and drops scripts, buttons and comments', () => {
	const md = pageMarkdown(
		page('<p>See <a href="/en/trebovanie/">the claim</a> and <a href="#deadline">the deadline</a>.</p><!-- note --><script>x()</script><button>Copy</button>'),
		BASE,
		`${BASE}/en/vyplata/`,
	);
	assert.equal(
		md,
		`See [the claim](${BASE}/en/trebovanie/) and [the deadline](${BASE}/en/vyplata/#deadline).`,
	);
});

test('page headings sit one level under the page title', () => {
	const md = pageMarkdown(page('<h2>When</h2><h3>Where</h3>'), BASE, `${BASE}/en/`);
	assert.equal(md, '### When\n\n#### Where');
});

test('a FAQ question stays a separate bold line above its answer', () => {
	const md = pageMarkdown(page('<details><summary><span>Question</span><span>?</span></summary><p>Answer.</p></details>'), BASE, `${BASE}/en/`);
	assert.equal(md, '**Question ?**\n\nAnswer.');
});

test('spans laid out as blocks do not glue into one word', () => {
	const md = pageMarkdown(page('<p><span>4</span><span>Payout</span></p>'), BASE, `${BASE}/en/`);
	assert.equal(md, '4 Payout');
});

test('a word next to a span laid out as a block does not glue to it', () => {
	const md = pageMarkdown(page('<p>Loans to customers<span class="assets-note">What people owe the bank.</span></p>'), BASE, `${BASE}/en/`);
	assert.equal(md, 'Loans to customers What people owe the bank.');
	const after = pageMarkdown(page('<p><span>Label</span>value</p>'), BASE, `${BASE}/en/`);
	assert.equal(after, 'Label value');
});

test('inline emphasis keeps its punctuation and existing spaces', () => {
	const md = pageMarkdown(page('<p>Ask <strong>AOD</strong>, then wait.</p>'), BASE, `${BASE}/en/`);
	assert.equal(md, 'Ask **AOD**, then wait.');
});

test('links print as [text](url), never as <url> autolinks or with empty text', () => {
	const md = pageMarkdown(
		page('<p>Write to <a href="mailto:info@example.com">info@example.com</a>.</p><p><a href="/img/a.webp" title="Click to enlarge"><img src="/img/a.webp"></a></p>'),
		BASE,
		`${BASE}/en/`,
	);
	assert.equal(md, 'Write to [info@example.com](mailto:info@example.com).');
});

test('a block shared by every page is dropped, a block only some pages have stays', () => {
	const shared = commonBlocks(['Intro A\n\nShared tail', 'Intro B\n\nShared tail\n\nOnly B']);
	assert.deepEqual([...shared], ['Shared tail']);
	assert.equal(dedupeBlocks('Intro B\n\nShared tail\n\nOnly B', shared), 'Intro B\n\nOnly B');
});

test('a block repeated right after itself is kept once, a later repeat stays', () => {
	assert.equal(dedupeBlocks('A\n\nA\n\n\n\nB\n\nA'), 'A\n\nB\n\nA');
});
