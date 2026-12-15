import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mergePageJsonLd } from '../src/seo/jsonld-merge.mjs';

const ID = 'https://alta.smolevich.com/voprosy/#webpage';
const block = (doc) => `<script type="application/ld+json">${JSON.stringify(doc)}</script>`;
const blocksOf = (html) =>
	html.split('<script type="application/ld+json">').slice(1).map((s) => JSON.parse(s.split('</script>')[0]));
const head = { '@context': 'https://schema.org', '@graph': [{ '@type': 'FAQPage', '@id': ID, url: 'u', name: 'n' }] };

test('a body definition of the page folds into the typed head node', () => {
	const faq = { '@context': 'https://schema.org', '@id': ID, mainEntity: [{ '@type': 'Question', name: 'q?' }] };
	const docs = blocksOf(mergePageJsonLd(`<head>${block(head)}</head><body>${block(faq)}</body>`));
	assert.deepEqual(docs, [{ ...head, '@graph': [{ ...head['@graph'][0], mainEntity: faq.mainEntity }] }]);
});

test('nodes next to the page definition move into the head graph', () => {
	const list = { '@type': 'ItemList', '@id': 'x#itemlist' };
	const news = { '@context': 'https://schema.org', '@graph': [{ '@id': ID, mainEntity: { '@id': 'x#itemlist' } }, list] };
	const [doc, ...rest] = blocksOf(mergePageJsonLd(block(head) + block(news)));
	assert.deepEqual([doc['@graph'].length, rest.length, doc['@graph'][1]], [2, 0, list]);
});

test('a conflicting value stops the build instead of being lost', () => {
	const other = { '@context': 'https://schema.org', '@id': ID, name: 'other' };
	assert.throws(() => mergePageJsonLd(block(head) + block(other)), /conflicting "name"/);
});

test('a page with one definition is left byte for byte', () => {
	const html = `<head>${block(head)}</head>`;
	assert.equal(mergePageJsonLd(html), html);
});

test('a page node under another page id stops the build', () => {
	const stray = { '@context': 'https://schema.org', '@id': 'https://alta.smolevich.com/other/#webpage', hasPart: [] };
	assert.throws(() => mergePageJsonLd(block(head) + block(stray)), /not this page/);
});
