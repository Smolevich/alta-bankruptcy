// Run by hand: node --test src/seo/site.test.mjs
// It is not in CI: a new CI step or a package.json script would need CODEOWNERS approval (see docs/seo-site-json.md).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import site from './site.json' with { type: 'json' };
import { pageSlug, jsonLd, buildHead, modernizeFavicon, entryId, fixOpenGraph, twitterFromOpenGraph } from './head.mjs';

const config = readFileSync('astro.config.mjs', 'utf8');

test('astro.config keeps the same site names, description and Bing tag as site.json', () => {
	for (const l of Object.values(site.langs)) assert.ok(config.includes(l.siteName), l.siteName);
	assert.ok(config.includes(site.langs.ru.siteDescription));
	assert.ok(config.includes(site.verification['msvalidate.01']));
	assert.ok(config.includes(`const SITE = '${site.url}'`));
});

test('each language has its own og image file with the declared type and size', () => {
	assert.equal(site.ogImage.type, 'image/png');
	for (const l of Object.values(site.langs)) {
		assert.ok(l.ogImage.startsWith(`${site.url}/`), l.ogImage);
		const png = readFileSync(`public/${l.ogImage.slice(site.url.length + 1)}`);
		assert.equal(png.toString('latin1', 1, 4), 'PNG', l.ogImage);
		assert.equal(png.readUInt32BE(16), site.ogImage.width, l.ogImage);
		assert.equal(png.readUInt32BE(20), site.ogImage.height, l.ogImage);
	}
	assert.ok(existsSync('public/apple-touch-icon.png'));
});

// Starlight's own Open Graph tags, as it writes them on every page.
const starlightOg = (lang) => [
	{ tag: 'meta', attrs: { property: 'og:type', content: 'article' } },
	{ tag: 'meta', attrs: { property: 'og:locale', content: lang } },
	{ tag: 'meta', attrs: { property: 'og:site_name', content: 's' } },
];
const og = (head, name) => head.filter((h) => h.attrs?.property === name).map((h) => h.attrs.content);

test('entry id of a page in each language', () => {
	assert.equal(entryId('ru', 'index'), 'index');
	assert.equal(entryId('en', 'index'), 'en');
	assert.equal(entryId('sr-Latn', 'vyplata'), 'sr/vyplata');
});

test('home pages are og:type website, inner pages stay article', () => {
	const home = starlightOg('en');
	fixOpenGraph(home, { lang: 'en', slug: 'index', hasEntry: () => true });
	assert.deepEqual(og(home, 'og:type'), ['website']);
	const inner = starlightOg('en');
	fixOpenGraph(inner, { lang: 'en', slug: 'pomoch', hasEntry: () => true });
	assert.deepEqual(og(inner, 'og:type'), ['article']);
});

test('og:locale is ll_CC and alternates list only existing translations', () => {
	const head = starlightOg('sr-Latn');
	fixOpenGraph(head, { lang: 'sr-Latn', slug: 'vyplata', hasEntry: (id) => id === 'vyplata' });
	assert.deepEqual(og(head, 'og:locale'), ['sr_RS']);
	assert.deepEqual(og(head, 'og:locale:alternate'), ['ru_RU']);
	const full = starlightOg('ru');
	fixOpenGraph(full, { lang: 'ru', slug: 'index', hasEntry: () => true });
	assert.deepEqual(og(full, 'og:locale:alternate'), ['en_US', 'sr_RS']);
});

test('og image tags follow the page language', () => {
	const head = buildHead({ lang: 'en', slug: 'x', title: 't', description: 'd', hasOwnImage: false });
	assert.deepEqual(og(head, 'og:image'), [`${site.url}/og-en.png`]);
	assert.deepEqual(og(head, 'og:image:type'), ['image/png']);
	assert.deepEqual(og(head, 'og:image:alt'), [site.langs.en.ogAlt]);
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
	assert.ok(!('creator' in web), 'author already names the person');
	assert.deepEqual(web.publisher, person);
	assert.deepEqual(web.author, person);
	assert.deepEqual(web.spatialCoverage, { '@type': 'Country', name: 'Serbia' });
	assert.equal(web.about.length, 4);
	assert.ok(!web.sameAs.some((u) => new URL(u).hostname === 'github.com'), 'source code is not the resource');
	for (const k of ['areaServed', 'knowsAbout', 'email', 'slogan', 'logo', 'brand', 'contactPoint']) assert.ok(!(k in web), k);
	assert.ok(!graph.some((n) => n['@type'] === 'Organization'));
	assert.ok(!('parentOrganization' in web));
});

const PERSON = { '@id': ['https:/', 'smolevich.com', '#person'].join('/') };
const EXPECTED_WEBSITE = {
	'@id': `${site.url}/#website`,
	url: `${site.url}/`,
	name: 'Вкладчики ALTA: что дальше',
	alternateName: ["ALTA depositors: what's next", 'Štediše ALTA banke: šta dalje', 'alta.smolevich.com'],
	description:
		'Независимый некоммерческий информационный ресурс для вкладчиков ALTA banka в Сербии: страховые выплаты, процедура банкротства, документы и официальные источники.',
	inLanguage: ['ru', 'en', 'sr-Latn'],
	author: PERSON,
	publisher: PERSON,
};

function assertWebsite(web, where) {
	for (const [k, v] of Object.entries(EXPECTED_WEBSITE)) assert.deepEqual(web[k], v, `${where}: ${k}`);
	assert.ok(!('creator' in web) && !('dateModified' in web), where);
	assert.ok(web.about.length > 0 && web.about.every((t) => t['@type'] === 'Thing' && t.name && !t['@id']), where);
}

test('every home page carries the compact person node the WebSite points to', () => {
	for (const lang of Object.keys(site.langs)) {
		const people = jsonLd({ lang, slug: 'index', title: 't', description: 'd' })['@graph'].filter((n) => n['@type'] === 'Person');
		assert.deepEqual(people, [
			{ '@type': 'Person', ...PERSON, name: 'Stanislav Shupilkin', url: ['https:/', 'smolevich.com', ''].join('/') },
		], lang);
	}
});

test('every language emits the same single WebSite node', () => {
	for (const lang of Object.keys(site.langs)) {
		assertWebsite(jsonLd({ lang, slug: 'index', title: 't', description: 'd' })['@graph'][0], lang);
	}
});

test('the schema description is permanent: no payout sums or dates', () => {
	assert.doesNotMatch(site.website.description, /€|\d{2}\.\d{2}\.\d{4}/);
});

test('inner pages get a WebPage and the compact WebSite node; home pages get the full WebSite and the person', () => {
	assert.deepEqual(jsonLd({ lang: 'sr-Latn', slug: 'vyplata', title: 't', description: 'd' })['@graph'][1], {
		'@type': 'WebSite', '@id': `${site.url}/#website`, name: site.langs.ru.siteName, url: `${site.url}${site.langs.ru.path}`,
	});
	assert.equal(jsonLd({ lang: 'sr-Latn', slug: 'vyplata', title: 't', description: 'd' })['@graph'].length, 2);
	assert.equal(jsonLd({ lang: 'ru', slug: 'index', title: 't', description: 'd' })['@graph'].length, 3);
	assert.equal(jsonLd({ lang: 'ru', slug: 'novosti', title: 't', description: 'd' })['@graph'][0]['@type'], 'CollectionPage');
});

test('a page with its own og:image keeps it', () => {
	const own = buildHead({ lang: 'ru', slug: 'x', title: 't', description: 'd', hasOwnImage: true });
	assert.ok(!own.some((h) => h.attrs?.property === 'og:image'));
	const dflt = buildHead({ lang: 'ru', slug: 'x', title: 't', description: 'd', hasOwnImage: false });
	assert.ok(dflt.some((h) => h.attrs?.property === 'og:image' && h.attrs.content === site.langs.ru.ogImage));
});

test('twitter title, description and image repeat og:* in every language', () => {
	for (const lang of Object.keys(site.langs)) {
		const starlight = [
			{ tag: 'meta', attrs: { property: 'og:title', content: 't' } },
			{ tag: 'meta', attrs: { property: 'og:description', content: 'd' } },
		];
		const head = twitterFromOpenGraph([...starlight, ...buildHead({ lang, slug: 'x', title: 't', description: 'd', hasOwnImage: false })]);
		const content = (key, value) => head.filter((h) => h.attrs?.[key] === value).map((h) => h.attrs.content);
		for (const name of ['title', 'description', 'image']) {
			assert.deepEqual(content('name', `twitter:${name}`), content('property', `og:${name}`), `${lang} ${name}`);
		}
		assert.deepEqual(content('name', 'twitter:image'), [site.langs[lang].ogImage], lang);
	}
});

test('built pages carry the same tags (needs npm run build first)', { skip: !existsSync('dist/index.html') }, () => {
	for (const [file, l] of [['dist/index.html', 'ru'], ['dist/en/index.html', 'en'], ['dist/sr/index.html', 'sr-Latn']]) {
		const html = readFileSync(file, 'utf8');
		assert.ok(html.includes(`<meta property="og:image" content="${site.langs[l].ogImage}"/>`), file);
		assert.ok(html.includes('<meta property="og:type" content="website"/>'), file);
		assert.ok(html.includes(`<meta property="og:locale" content="${site.langs[l].ogLocale}"/>`), file);
		assert.equal([...html.matchAll(/property="og:locale:alternate"/g)].length, 2, file);
		assert.ok(html.includes('<meta name="twitter:card" content="summary_large_image"/>'), file);
		assert.ok(html.includes(`<meta name="twitter:image" content="${site.langs[l].ogImage}"/>`), file);
		for (const name of ['title', 'description', 'image']) {
			const og = html.match(new RegExp(`<meta property="og:${name}" content="([^"]*)"`))?.[1];
			assert.ok(og && html.includes(`<meta name="twitter:${name}" content="${og}"/>`), `${file} twitter:${name}`);
		}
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

// All JSON-LD nodes of a built page, nodes with the same @id merged into one the way JSON-LD reads them:
// FAQ markup in the body adds its questions to the head's page node instead of creating a second entity.
function pageGraph(html) {
	const byId = new Map();
	const nodes = [];
	for (const m of html.matchAll(/<script type="application\/ld\+json">(.*?)<\/script>/gs)) {
		const doc = JSON.parse(m[1]);
		for (const { '@context': _, ...node } of doc['@graph'] ?? [doc]) {
			const seen = node['@id'] && byId.get(node['@id']);
			if (seen) Object.assign(seen, node);
			else {
				nodes.push(node);
				if (node['@id']) byId.set(node['@id'], node);
			}
		}
	}
	return nodes;
}

test('built FAQ pages: one FAQPage with every visible question, FAQ sections of other pages hang off the page (needs npm run build first)', { skip: !existsSync('dist/index.html') }, () => {
	for (const dir of ['', 'en/', 'sr/']) {
		const html = readFileSync(`dist/${dir}voprosy/index.html`, 'utf8');
		const faqs = pageGraph(html).filter((n) => n['@type'] === 'FAQPage');
		assert.equal(faqs.length, 1, dir);
		assert.equal(faqs[0]['@id'], `${site.url}/${dir}voprosy/#webpage`);
		const visible = [...html.matchAll(/<div class="faq[^"]*"[^>]*>(.*?)<\/div>/gs)].flatMap((m) => m[1].match(/<details/g) ?? []);
		assert.equal(faqs[0].mainEntity.length, visible.length, dir);
		const home = pageGraph(readFileSync(`dist/${dir}index.html`, 'utf8')).find((n) => n['@id'] === `${site.url}/${dir}#webpage`);
		assert.equal(home['@type'], 'WebPage', dir);
		assert.ok(home.hasPart.every((q) => q['@type'] === 'Question'), dir);
	}
});

test('built news pages: CollectionPage lists every news item, each ListItem points at a real anchor (needs npm run build first)', { skip: !existsSync('dist/index.html') }, () => {
	for (const [dir, lang] of [['', 'ru'], ['en/', 'en'], ['sr/', 'sr']]) {
		const html = readFileSync(`dist/${dir}novosti/index.html`, 'utf8');
		const url = `${site.url}/${dir}novosti/`;
		const nodes = pageGraph(html);
		const page = nodes.find((n) => n['@id'] === `${url}#webpage`);
		assert.equal(page['@type'], 'CollectionPage', dir);
		assert.deepEqual(page.mainEntity, { '@id': `${url}#itemlist` }, dir);
		const list = nodes.find((n) => n['@id'] === `${url}#itemlist`);
		assert.equal(list['@type'], 'ItemList', dir);
		const count = readdirSync(`src/content/news/${lang}`).filter((f) => f.endsWith('.md')).length;
		assert.equal(list.itemListElement.length, count, dir);
		const ids = new Set([...html.matchAll(/<li id="([^"]+)"/g)].map((m) => m[1]));
		list.itemListElement.forEach((el, i) => {
			assert.equal(el.position, i + 1, dir);
			assert.ok(el.item['@id'].startsWith(`${url}#`), el.item['@id']);
			assert.ok(ids.has(el.item['@id'].slice(url.length + 1)), el.item['@id']);
		});
	}
});

test('built pages: one WebSite per home page, every WebPage is part of it, no studio (needs npm run build first)', { skip: !existsSync('dist/index.html') }, () => {
	const graph = (file) => pageGraph(readFileSync(file, 'utf8'));
	for (const [file, lang] of [['dist/index.html', 'ru'], ['dist/en/index.html', 'en'], ['dist/sr/index.html', 'sr-Latn']]) {
		const nodes = graph(file);
		const sites = nodes.filter((n) => n['@type'] === 'WebSite');
		assert.equal(sites.length, 1, file);
		assertWebsite(sites[0], file);
		assert.match(readFileSync(file, 'utf8'), new RegExp(`<html lang="${lang}"`), file);
	}
	for (const file of ['dist/index.html', 'dist/en/index.html', 'dist/sr/index.html', 'dist/sr/vyplata/index.html']) {
		const nodes = graph(file);
		assert.ok(!JSON.stringify(nodes).toLowerCase().includes('laviolab'), file);
		const pages = nodes.filter((n) => n['@id']?.endsWith('#webpage'));
		assert.equal(pages.length, 1, file);
		assert.deepEqual(pages[0].isPartOf, { '@id': `${site.url}/#website` }, file);
	}
	assert.equal(graph('dist/sr/vyplata/index.html').filter((n) => n['@type'] === 'WebSite').length, 1);
});

const PAGE_KEYS = ['@type', '@id', 'url', 'name', 'description', 'inLanguage', 'isPartOf', 'mainEntity', 'about', 'primaryImageOfPage', 'breadcrumb', 'dateModified'];

test('the page node carries only the shared page parameter set', () => {
	const node = jsonLd({ lang: 'en', slug: 'vyplata', title: 't', description: 'd' })['@graph'][0];
	assert.deepEqual(Object.keys(node).filter((k) => !PAGE_KEYS.includes(k)), []);
});

test('the page node is in the page language as a string, never the list of site languages', () => {
	for (const [lang, l] of Object.entries(site.langs)) {
		assert.equal(jsonLd({ lang, slug: 'zakony', title: 't', description: 'd' })['@graph'][0].inLanguage, l.locale);
	}
});

test('the page about the site is an AboutPage with no about: isPartOf already names the site', () => {
	const node = jsonLd({ lang: 'sr-Latn', slug: 'pomoch', title: 't', description: 'd' })['@graph'][0];
	assert.equal(node['@type'], 'AboutPage');
	assert.ok(!('about' in node));
});

test('page topics are taken only from the site topics, a page without topics has no about', () => {
	for (const [slug, page] of Object.entries(site.pages)) {
		for (const name of page.about ?? []) assert.ok(site.website.about.includes(name), `${slug}: ${name}`);
	}
	assert.ok(!('about' in jsonLd({ lang: 'ru', slug: 'ssylki', title: 't', description: 'd' })['@graph'][0]));
});

const ENTITIES = { amp: '&', quot: '"', '#39': "'", lt: '<', gt: '>' };
// One pass, so an escaped "&amp;quot;" stays "&quot;" instead of turning into a quote.
const unescapeHtml = (s) => s.replace(/&(amp|quot|#39|lt|gt);/g, (_, e) => ENTITIES[e]);

const OWN_ID = /^https:\/\/([a-z0-9-]+\.)?(laviolab|smolevich)\.com\/([^#]*\/)?#(organization|website|person|liubov|service|blog)$/;
const PAGE_TYPES = ['WebPage', 'AboutPage', 'ProfilePage', 'CollectionPage', 'FAQPage'];
const builtPages = (dir) =>
	readdirSync(dir, { recursive: true })
		.filter((f) => f.endsWith('index.html'))
		.map((f) => join(dir, f));

test('built pages: exactly one page node that matches the page head (needs npm run build first)', { skip: !existsSync('dist/index.html') }, () => {
	const files = builtPages('dist');
	assert.ok(files.length > 50, `only ${files.length} pages`);
	for (const file of files) {
		const html = readFileSync(file, 'utf8');
		const nodes = pageGraph(html);
		// A node with its own url (an FAQPage, say) would also act as a page node, so it counts too.
		const pages = nodes.filter((n) => PAGE_TYPES.includes(n['@type']) || (n.url && !['WebSite', 'Person'].includes(n['@type'])));
		assert.equal(pages.length, 1, file);
		const [page] = pages;
		const canonical = html.match(/<link rel="canonical" href="([^"]+)"/)[1];
		assert.equal(page.url, canonical, file);
		assert.equal(page['@id'], `${canonical}#webpage`, file);
		assert.equal(page.inLanguage, html.match(/<html lang="([^"]+)"/)[1], file);
		assert.deepEqual(page.isPartOf, { '@id': `${site.url}/#website` }, file);
		assert.equal(page.name, unescapeHtml(html.match(/<title>(.*?) \|/)[1]), file);
		// Every reference resolves in the page graph, isPartOf included (spec 6395); no own node twice.
		const ids = nodes.map((n) => n['@id']).filter(Boolean);
		const defined = new Set(ids);
		assert.equal(ids.length, defined.size, `${file}: a node is defined twice`);
		const { '@id': own, ...rest } = page;
		const refs = [...JSON.stringify(rest).matchAll(/"@id":"([^"]+)"/g)].map((m) => m[1]);
		for (const id of refs) assert.ok(defined.has(id), `${file}: ${id} is not defined in the page graph`);
		// Specs 6395 and 6399: an own Person, Organization, WebSite, Service or Blog cited by any node is in the graph too.
		const ownRefs = [...JSON.stringify(nodes).matchAll(/\{"@id":"([^"]+)"\}/g)].map((m) => m[1]).filter((id) => OWN_ID.test(id));
		for (const id of ownRefs) assert.ok(defined.has(id), `${file}: own ${id} is not defined in the page graph`);
		assert.ok(!('dateModified' in page), file);
	}
});

test('every built page with Open Graph has twitter:* equal to og:* (needs npm run build first)', { skip: !existsSync('dist/index.html') }, () => {
	const tag = (html, attr, name) => html.match(new RegExp(`<meta ${attr}="${name}" content="([^"]*)"`))?.[1];
	for (const rel of readdirSync('dist', { recursive: true }).filter((f) => f.endsWith('.html'))) {
		const html = readFileSync(join('dist', rel), 'utf8');
		if (!html.includes('property="og:title"')) continue;
		assert.equal(tag(html, 'name', 'twitter:card'), 'summary_large_image', rel);
		for (const name of ['title', 'description', 'image']) {
			assert.equal(tag(html, 'name', `twitter:${name}`), tag(html, 'property', `og:${name}`), `${rel} ${name}`);
		}
	}
});
