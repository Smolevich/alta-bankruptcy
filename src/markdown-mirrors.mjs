// Markdown twins of the public pages (/vyplata/ → /vyplata.md), for agents that prefer clean text to markup.
// Built from the rendered pages in dist/ like llms-full.txt, so components, FAQ answers and sources read
// exactly as on the page. Which pages get a twin is decided once, in route-data.ts: a page whose <head>
// links a text/markdown alternate gets the file, every other page (404, noindex) gets neither.
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fromHtml } from 'hast-util-from-html';
import { select } from 'hast-util-select';
import site from './seo/site.json' with { type: 'json' };
import { authorUrl, frontmatter, nodeMarkdown } from './llms.mjs';
import { pagePath } from './sitemap-lastmod.mjs';

const LABELS = {
	ru: { author: 'Автор', checked: 'Проверено', html: 'HTML-версия' },
	en: { author: 'Author', checked: 'Checked', html: 'HTML version' },
	sr: { author: 'Autor', checked: 'Provereno', html: 'HTML verzija' },
};

const LANG_DIRS = ['en', 'sr'];
const HOMES = new Set(Object.values(site.langs).map((l) => l.path));

/** '/' → '/index.md', '/en/' → '/en/index.md', '/en/vyplata/' → '/en/vyplata.md'. */
export function markdownPath(htmlPath) {
	return HOMES.has(htmlPath) ? `${htmlPath}index.md` : `${htmlPath.replace(/\/$/, '')}.md`;
}

/** The <link rel="alternate" type="text/markdown"> head entry for an absolute page URL. */
export function markdownLink(url) {
	const { origin, pathname } = new URL(url);
	return { tag: 'link', attrs: { rel: 'alternate', type: 'text/markdown', href: `${origin}${markdownPath(pathname)}` } };
}

function langOfFile(file) {
	return LANG_DIRS.find((l) => file.startsWith(`${l}/`)) ?? 'ru';
}

/**
 * The Markdown twin of one built page, or null when the page does not link one.
 * `file` is the content file relative to the docs folder, `src` its text, `html` the built page.
 */
export function pageMirror({ file, src, html }) {
	const tree = fromHtml(html);
	const link = select('link[rel="alternate"][type="text/markdown"]', tree);
	if (!link) return null;
	const url = `${site.url}${pagePath(file)}`;
	const fm = frontmatter(src);
	const t = LABELS[langOfFile(file)];
	const byline = [`${t.author}: [${site.author}](${authorUrl})`, fm.checked && `${t.checked}: ${fm.checked}`, `${t.html}: ${url}`]
		.filter(Boolean)
		.join(' · ');
	const content = select('.sl-markdown-content', tree);
	const sources = select('aside.sources', tree);
	const parts = [
		`# ${fm.title}`,
		byline,
		content && nodeMarkdown(content, site.url, url, { shift: false }),
		sources && nodeMarkdown(sources, site.url, url, { shift: false }),
	];
	return { path: new URL(String(link.properties.href)).pathname, text: `${parts.filter(Boolean).join('\n\n')}\n` };
}

function contentFiles(docsDir) {
	return readdirSync(docsDir, { recursive: true })
		.map((f) => String(f).split('\\').join('/'))
		.filter((f) => /\.mdx?$/.test(f))
		.sort();
}

export function writeMarkdownMirrors({ distDir, docsDir, log = console.log }) {
	let count = 0;
	for (const file of contentFiles(docsDir)) {
		const htmlFile = join(distDir, pagePath(file), 'index.html');
		// A draft is not built, so it has nothing to mirror.
		if (!existsSync(htmlFile)) continue;
		const mirror = pageMirror({ file, src: readFileSync(join(docsDir, file), 'utf8'), html: readFileSync(htmlFile, 'utf8') });
		if (!mirror) continue;
		const target = join(distDir, mirror.path);
		mkdirSync(dirname(target), { recursive: true });
		writeFileSync(target, mirror.text);
		count += 1;
	}
	log(`markdown mirrors: ${count} pages`);
}
