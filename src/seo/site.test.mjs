// Run by hand: node --test src/seo/site.test.mjs
// It is not in CI: a new CI step or a package.json script would need CODEOWNERS approval (see docs/seo-site-json.md).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import site from './site.json' with { type: 'json' };
import { pageSlug, jsonLd, buildHead, modernizeFavicon } from './head.mjs';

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

test('the project is a WebSite by the person, with no organization node or parent', () => {
	const graph = jsonLd({ lang: 'en', slug: 'index', title: 't', description: 'd' })['@graph'];
	const web = graph[0];
	const person = { '@id': ['https:/', 'smolevich.com', '#person'].join('/') };
	assert.equal(web['@type'], 'WebSite');
	assert.deepEqual(web.creator, person);
	assert.deepEqual(web.publisher, person);
	assert.deepEqual(web.author, person);
	assert.deepEqual(web.spatialCoverage, { '@type': 'Country', name: 'Serbia' });
	assert.equal(web.about.length, 4);
	assert.ok(!web.sameAs.some((u) => new URL(u).hostname === 'github.com'), 'source code is not the resource');
	for (const k of ['areaServed', 'knowsAbout', 'email', 'slogan', 'logo', 'brand', 'contactPoint']) assert.ok(!(k in web), k);
	assert.ok(!graph.some((n) => n['@type'] === 'Organization'));
	assert.ok(!('parentOrganization' in web));
	assert.equal(web.alternateName.length, 2);
});

test('the schema description is permanent: no payout sums or dates', () => {
	for (const l of Object.values(site.langs)) assert.doesNotMatch(l.schemaDescription, /€|\d{2}\.\d{2}\.\d{4}/);
});

test('inner pages get only a WebPage node; home pages also get the WebSite', () => {
	assert.equal(jsonLd({ lang: 'sr-Latn', slug: 'vyplata', title: 't', description: 'd' })['@graph'].length, 1);
	assert.equal(jsonLd({ lang: 'ru', slug: 'index', title: 't', description: 'd' })['@graph'].length, 2);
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

test('indexable pages get the shared robots standard, a page with its own noindex keeps it', () => {
	const robots = (head) => head.filter((h) => h.attrs?.name === 'robots').map((h) => h.attrs.content);
	const open = buildHead({ lang: 'ru', slug: 'x', title: 't', description: 'd', hasOwnImage: false });
	assert.deepEqual(robots(open), [site.robots]);
	const closed = buildHead({ lang: 'ru', slug: 'x', title: 't', description: 'd', hasOwnImage: false, hasOwnRobots: true });
	assert.deepEqual(robots(closed), []);
});

test('head points at llms.txt with rel=describedby and has no llms-full link', () => {
	const head = buildHead({ lang: 'ru', slug: 'x', title: 't', description: 'd', hasOwnImage: false });
	const links = head.filter((h) => h.tag === 'link' && /llms/.test(h.attrs?.href ?? ''));
	assert.deepEqual(links.map((h) => h.attrs), [{ rel: 'describedby', href: `${site.url}/llms.txt` }]);
});

test('Starlight shortcut icon becomes rel="icon"', () => {
	const head = [{ tag: 'link', attrs: { rel: 'shortcut icon', href: '/favicon.svg', type: 'image/svg+xml' } }];
	modernizeFavicon(head);
	assert.deepEqual(head[0].attrs, { rel: 'icon', href: '/favicon.svg', type: 'image/svg+xml', sizes: 'any' });
});

test('built pages: one robots tag, noindex pages stay closed, no shortcut icon (needs npm run build first)', { skip: !existsSync('dist/index.html') }, () => {
	for (const [file, content] of [['dist/index.html', site.robots], ['dist/kejsy/index.html', 'noindex, follow']]) {
		const html = readFileSync(file, 'utf8');
		assert.deepEqual([...html.matchAll(/<meta name="robots" content="([^"]*)"/g)].map((m) => m[1]), [content], file);
		assert.ok(!html.includes('rel="shortcut icon"'), file);
	}
	assert.ok(!readFileSync('dist/404.html', 'utf8').includes('name="robots"'));
});
