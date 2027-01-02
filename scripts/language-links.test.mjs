import { test } from 'node:test';
import assert from 'node:assert/strict';
import { languageLinks, pagePath } from '../src/lib/language-links.mjs';

const LOCALES = { root: { label: 'Русский', lang: 'ru' }, en: { label: 'English', lang: 'en' }, sr: { label: 'Srpski', lang: 'sr-Latn' } };
const hrefs = (current, pathname, written) =>
	languageLinks({ locales: LOCALES, current, pathname, written: new Set(written) }).map((link) => link.href);

test('the switcher links the same page in every other language', () => {
	assert.deepEqual(hrefs(undefined, '/bank/', ['/bank/', '/en/bank/', '/sr/bank/']), [null, '/en/bank/', '/sr/bank/']);
	assert.deepEqual(hrefs('sr', '/sr/', ['/', '/en/', '/sr/']), ['/', '/en/', null]);
});

test('the switcher has no link to a page that does not exist', () => {
	assert.deepEqual(hrefs(undefined, '/bank/', ['/bank/', '/en/bank/']), [null, '/en/bank/', null]);
	assert.deepEqual(hrefs('en', '/en/404/', []), [null, null, null]);
});

test('the index entry of a language is its home page', () => {
	assert.deepEqual(['index', 'en', 'sr/index'].map(pagePath), ['/', '/en/', '/sr/']);
});
