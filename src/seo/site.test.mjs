// Run by hand: node --test src/seo/site.test.mjs
// It is not in CI: a new CI step or a package.json script would need CODEOWNERS approval (see docs/seo-site-json.md).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import site from './site.json' with { type: 'json' };
import { pageSlug, jsonLd, buildHead } from './head.mjs';

const config = readFileSync('astro.config.mjs', 'utf8');

test('astro.config keeps the same site names, description and Bing tag as site.json', () => {
	for (const l of Object.values(site.langs)) assert.ok(config.includes(l.siteName), l.siteName);
	assert.ok(config.includes(site.langs.ru.siteDescription));
	assert.ok(config.includes(site.verification['msvalidate.01']));
	assert.ok(config.includes(`const SITE = '${site.url}'`));
});

test('og image file exists and has the declared size', () => {
	const png = readFileSync('public/og.png');
	assert.equal(png.readUInt32BE(16), site.ogImage.width);
	assert.equal(png.readUInt32BE(20), site.ogImage.height);
	assert.ok(site.ogImage.url.endsWith('/og.png'));
	assert.ok(existsSync('public/apple-touch-icon.png'));
});

test('slug is the same for every language of a page', () => {
	assert.equal(pageSlug('index', 'ru'), 'index');
	assert.equal(pageSlug('en', 'en'), 'index');
	assert.equal(pageSlug('sr', 'sr-Latn'), 'index');
	assert.equal(pageSlug('en/vyplata', 'en'), 'vyplata');
	assert.equal(pageSlug('vyplata', 'ru'), 'vyplata');
});

test('organization is tied to the person only, with no parent, email or phone', () => {
	const org = jsonLd({ lang: 'en', slug: 'index', title: 't', description: 'd' })['@graph'][0];
	assert.equal(org['@type'], 'Organization');
	assert.deepEqual(org.founder, { '@id': ['https:/', 'smolevich.com', '#person'].join('/') });
	for (const k of ['parentOrganization', 'email', 'telephone']) assert.ok(!(k in org), k);
	assert.deepEqual(org.areaServed, [{ '@type': 'Country', name: 'Serbia' }, 'Worldwide']);
	assert.equal(org.alternateName.length, 2);
});

test('inner pages get only a WebPage node; home pages get all three', () => {
	assert.equal(jsonLd({ lang: 'sr-Latn', slug: 'vyplata', title: 't', description: 'd' })['@graph'].length, 1);
	assert.equal(jsonLd({ lang: 'ru', slug: 'index', title: 't', description: 'd' })['@graph'].length, 3);
	assert.equal(jsonLd({ lang: 'ru', slug: 'novosti', title: 't', description: 'd' })['@graph'][0]['@type'], 'CollectionPage');
});

test('a page with its own og:image keeps it', () => {
	const own = buildHead({ lang: 'ru', slug: 'x', title: 't', description: 'd', hasOwnImage: true });
	assert.ok(!own.some((h) => h.attrs?.property === 'og:image'));
	const dflt = buildHead({ lang: 'ru', slug: 'x', title: 't', description: 'd', hasOwnImage: false });
	assert.ok(dflt.some((h) => h.attrs?.property === 'og:image' && h.attrs.content === site.ogImage.url));
});

test('built pages carry the same tags (needs npm run build first)', { skip: !existsSync('dist/index.html') }, () => {
	for (const [file, l] of [['dist/index.html', 'ru'], ['dist/en/index.html', 'en'], ['dist/sr/index.html', 'sr-Latn']]) {
		const html = readFileSync(file, 'utf8');
		assert.ok(html.includes(`<meta property="og:image" content="${site.ogImage.url}"/>`), file);
		assert.ok(html.includes('<meta name="twitter:card" content="summary_large_image"/>'), file);
		const url = `${site.url}${site.langs[l].path}#webpage`;
		assert.ok(html.includes(`"@id":"${url}"`), file);
	}
});
