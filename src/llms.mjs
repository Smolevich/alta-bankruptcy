// Shared pieces of llms.txt and llms-full.txt. llms-full.txt is built from the rendered pages in dist/
// after `astro build`, so it carries exactly the text visitors see, components and FAQ answers included.
import { readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fromHtml } from 'hast-util-from-html';
import { matches, select } from 'hast-util-select';
import { toMdast } from 'hast-util-to-mdast';
import { gfmToMarkdown } from 'mdast-util-gfm';
import { toMarkdown } from 'mdast-util-to-markdown';
import { parse } from 'yaml';
import site from './seo/site.json' with { type: 'json' };
import { isNoindex, pagePath } from './sitemap-lastmod.mjs';

export const TITLE = 'Вкладчики ALTA: что дальше';

// The person site is not in the trusted-domain registry, which scans literal URLs (see src/seo/head.mjs).
export const authorUrl = ['https:/', site.website.creator.host, ''].join('/');

export const AUTHORS = `This independent, non-commercial information resource was created and published by [Stanislav Shupilkin](${authorUrl}) for ALTA Banka depositors in Serbia. It is not an official resource of the bank or government authorities.`;

// Same order as LANGS in src/i18n.ts, which a plain .mjs run by node --test cannot import.
export const LANGS = ['ru', 'en', 'sr'];

export const LANG_NAMES = { ru: 'Russian', en: 'English', sr: 'Serbian' };

// Interactive widgets and decoration have no text worth reading; the answer text stays.
const DROP =
	'script, style, svg, noscript, template, button, form, input, select, textarea, output, img, picture, video, audio, iframe, canvas, [hidden], [aria-hidden="true"], .sr-only, .sl-anchor-link';

// Components lay out spans as separate blocks with CSS; as text they would glue together ("4Payout").
const SPACED = new Set(['span', 'label', 'small', 'time', 'strong', 'b', 'em']);

function dropped(node) {
	return node.type === 'comment' || (node.type === 'element' && matches(DROP, node));
}

const spaced = (node) => node?.type === 'element' && SPACED.has(node.tagName);

/* Two neighbours that would run together as text: two such spans, a word right before one
   ("Loans to customers<span>What…</span>"), or one right before a word. Punctuation after a span
   ("<strong>AOD</strong>,") and whitespace already there are left alone. */
function glues(child, next) {
	if (!next) return false;
	if (spaced(child) && spaced(next)) return true;
	if (child.type === 'text' && spaced(next)) return /\S$/.test(child.value);
	if (spaced(child) && next.type === 'text') return /^[\p{L}\p{N}]/u.test(next.value);
	return false;
}

function prune(node) {
	if (!node.children) return node;
	const kept = node.children.filter((child) => !dropped(child)).map(prune);
	node.children = kept.flatMap((child, i) => {
		const next = kept[i + 1];
		return glues(child, next) ? [child, { type: 'text', value: ' ' }] : [child];
	});
	return node;
}

function textOf(node) {
	if (node.type === 'text') return node.value;
	return (node.children ?? []).map(textOf).join('');
}

function summaryText(node) {
	return textOf(node).replace(/\s+/g, ' ').trim();
}

function absolutizeLinks(node, base, pageUrl) {
	if (node.type === 'element' && node.tagName === 'a' && typeof node.properties.href === 'string') {
		const href = node.properties.href;
		if (href.startsWith('/')) node.properties.href = `${base}${href}`;
		else if (href.startsWith('#')) node.properties.href = `${pageUrl}${href}`;
	}
	for (const child of node.children ?? []) absolutizeLinks(child, base, pageUrl);
}

// Image zoom links have no text left once the image is dropped.
function dropEmptyLinks(node) {
	if (!node.children) return;
	node.children = node.children.filter((child) => !(child.type === 'link' && !mdText(child).trim()));
	for (const child of node.children) {
		if (child.type === 'link') delete child.title;
		dropEmptyLinks(child);
	}
}

function mdText(node) {
	return node.value ?? (node.children ?? []).map(mdText).join('');
}

function shiftHeadings(node) {
	if (node.type === 'heading') node.depth = Math.min(6, node.depth + 1);
	for (const child of node.children ?? []) shiftHeadings(child);
}

/** The article body of a built Starlight page as Markdown, headings one level down (the page title is ##). */
export function pageMarkdown(html, base, pageUrl) {
	const content = select('.sl-markdown-content', fromHtml(html));
	return content ? nodeMarkdown(content, base, pageUrl) : '';
}

/** A rendered HTML subtree as Markdown with absolute links; `shift` moves headings one level down. */
export function nodeMarkdown(content, base, pageUrl, { shift = true } = {}) {
	prune(content);
	absolutizeLinks(content, base, pageUrl);
	const mdast = toMdast(content, {
		handlers: {
			// A <summary> as plain text would run into the answer under it.
			summary: (_state, node) => ({
				type: 'paragraph',
				children: [{ type: 'strong', children: [{ type: 'text', value: summaryText(node) }] }],
			}),
		},
	});
	if (shift) shiftHeadings(mdast);
	dropEmptyLinks(mdast);
	// resourceLink: an autolink would print the bare URL in angle brackets, which reads as leftover markup.
	return toMarkdown(mdast, { extensions: [gfmToMarkdown()], bullet: '-', rule: '-', resourceLink: true }).trim();
}

/** Frontmatter of a content file as an object. */
export function frontmatter(src) {
	const head = src.match(/^---\n([\s\S]*?)\n---/)?.[1];
	return head ? parse(head) : {};
}

/** URLs listed in the built sitemap files: what search engines may index. */
export function sitemapUrls(distDir) {
	const urls = new Set();
	for (const f of readdirSync(distDir).filter((name) => /^sitemap-\d+\.xml$/.test(name))) {
		for (const m of readFileSync(join(distDir, f), 'utf8').matchAll(/<loc>([^<]+)<\/loc>/g)) urls.add(m[1]);
	}
	return urls;
}

/** A page path in any language → { ru: '/vyplata/', en: '/en/vyplata/', sr: '/sr/vyplata/' }. */
export function languagePaths(path) {
	const rest = path.replace(/^\/(en|sr)\//, '/');
	return { ru: rest, en: `/en${rest}`, sr: `/sr${rest}` };
}

/** 'en/vyplata.mdx' → 'en', 'vyplata.mdx' → 'ru'. */
export function langOfFile(file) {
	return /^(en|sr)\//.test(file) ? file.slice(0, 2) : 'ru';
}

function sourceLine(s) {
	const copy = s.copy ? `; copy: ${s.copy.startsWith('/') ? site.url + s.copy : s.copy}` : '';
	return `- [${s.title}](${s.url}) (${s.kind}, ${s.date}${copy})`;
}

/** Markdown blocks separated by blank lines. */
function blocks(md) {
	return md.split(/\n{2,}/).filter((b) => b.trim());
}

/** Blocks found in every page body: a shared tail or caption, not page content. */
export function commonBlocks(bodies) {
	if (bodies.length < 2) return new Set();
	const [first, ...rest] = bodies.map((b) => new Set(blocks(b)));
	return new Set([...first].filter((b) => rest.every((set) => set.has(b))));
}

/** Drops shared blocks and a block that repeats the one right before it. */
export function dedupeBlocks(md, shared = new Set()) {
	const kept = blocks(md).filter((b) => !shared.has(b));
	return kept.filter((b, i) => i === 0 || b !== kept[i - 1]).join('\n\n');
}

/**
 * A page for llms-full.txt: the text in its own language, link to the page, its other language versions,
 * the date it was last checked and its sources. Pages outside the sitemap (noindex, private,
 * served by the backend) give null.
 */
export function pageEntry({ file, src, html, indexable }) {
	const path = pagePath(file);
	const url = `${site.url}${path}`;
	if (isNoindex(src) || !indexable.has(url)) return null;
	const fm = frontmatter(src);
	const lang = langOfFile(file);
	const langs = languagePaths(path);
	return {
		title: fm.title,
		url,
		checked: fm.checked,
		other: ['ru', 'en', 'sr'].filter((l) => l !== lang).map((l) => `[${LANG_NAMES[l]}](${site.url}${langs[l]})`).join(' · '),
		body: pageMarkdown(html, site.url, url),
		sources: fm.sources ?? [],
	};
}

export function pageSection(entry, shared = new Set()) {
	return [
		`## ${entry.title}`,
		[`Source: ${entry.url}`, `Last checked: ${entry.checked}`, `Other languages: ${entry.other}`].join('  \n'),
		dedupeBlocks(entry.body, shared),
		entry.sources.length > 0 && `### Sources\n\n${entry.sources.map(sourceLine).join('\n')}`,
	]
		.filter(Boolean)
		.join('\n\n');
}

// Home first, the rest in path order, so the file reads like the site.
function pageOrder(a, b) {
	const home = (f) => (/^((en|sr)\/)?index\.mdx$/.test(f) ? 0 : 1);
	return home(a) - home(b) || a.localeCompare(b);
}

// Russian pages are in the docs root, the others in a folder named after the language.
function docFiles(docsDir, lang) {
	const dir = lang === 'ru' ? docsDir : join(docsDir, lang);
	return readdirSync(dir, { withFileTypes: true })
		.filter((f) => f.isFile() && /\.mdx?$/.test(f.name))
		.map((f) => (lang === 'ru' ? f.name : `${lang}/${f.name}`))
		.sort(pageOrder);
}

export function buildLlmsFull({ distDir, docsDir }) {
	const indexable = sitemapUrls(distDir);
	const sections = LANGS.flatMap((lang) => {
		const entries = docFiles(docsDir, lang)
			.map((file) => {
				const src = readFileSync(join(docsDir, file), 'utf8');
				const html = readFileSync(join(distDir, pagePath(file), 'index.html'), 'utf8');
				return pageEntry({ file, src, html, indexable });
			})
			.filter(Boolean);
		// Shared blocks are found within one language: the same tail in another language is a different text.
		const shared = commonBlocks(entries.map((e) => e.body));
		return entries.map((e) => pageSection(e, shared));
	});
	const intro = [
		`# ${TITLE}`,
		`> Full public text of ${site.url}/ in three languages: Russian (default), English and Serbian (Latin), one section per page, built from the site on every deploy. The Russian pages come first, then the English, then the Serbian; each section links its other language versions. Every page has a "Last checked" date and its sources; "official" marks government bodies, courts, banks and the regulator. Index: ${site.url}/llms.txt`,
		`### Authors and affiliation\n\n${AUTHORS}`,
	];
	return { text: `${[...intro, ...sections.map((s) => `---\n\n${s}`)].join('\n\n')}\n`, pages: sections.length };
}

export function writeLlmsFull({ distDir, docsDir, log = console.log }) {
	const { text, pages } = buildLlmsFull({ distDir, docsDir });
	writeFileSync(join(distDir, 'llms-full.txt'), text);
	log(`llms-full.txt: ${pages} pages, ${Buffer.byteLength(text)} bytes`);
}
