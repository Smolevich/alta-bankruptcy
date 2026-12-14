import type { APIRoute } from 'astro';
import { getCollection } from 'astro:content';
import { AUTHORS, LANG_NAMES, TITLE, languagePaths } from '../llms.mjs';
import { noindexPaths, pagePath } from '../sitemap-lastmod.mjs';

// One version of the file (English, the language for international readers); every page links its
// Russian and Serbian versions instead of repeating the whole list three times.
const LANG = 'en';

// The account-opening statistics page is served by the backend, it is not in the docs collection.
const ACCOUNT_STATS =
	'- [Depositors’ experience: where accounts get opened](%s/account/stats): in which Serbian banks ALTA depositors got or were refused an account and what the bank asked for. Answers from depositors themselves, checked by a moderator; not a ranking and not bank rules. Updated with every answer. In Russian.';

const NOINDEX = noindexPaths('./src/content/docs');

// Built from content on every build, so it does not lag behind the pages.
export const GET: APIRoute = async ({ site }) => {
	const base = site!.origin;
	const pages = (await getCollection('docs'))
		// The main en page has the id 'en', without a slash.
		.filter((d) => d.id === LANG || d.id.startsWith(`${LANG}/`))
		.map((d) => ({ doc: d, path: pagePath(`${d.id === LANG ? `${LANG}/index` : d.id}.mdx`) }))
		.filter(({ path }) => !NOINDEX.has(path))
		.sort((a, b) => a.doc.id.localeCompare(b.doc.id));
	const news = (await getCollection('news'))
		.filter((n) => n.id.startsWith(`${LANG}/`))
		.sort((a, b) => b.data.date.getTime() - a.data.date.getTime());
	const lines = [
		`# ${TITLE}`,
		'',
		'> Open reference for depositors of ALTA bank (Serbia), especially those with more than EUR 50,000: up to EUR 50,000 is repaid by AOD, the rest goes through the bank bankruptcy. Every figure has a source. Languages: ru (default), en, sr (Latin); the pages below are in English, each with links to its Russian and Serbian versions.',
		'',
		'### Authors and affiliation',
		'',
		AUTHORS,
		'',
		'## Pages',
	];
	for (const { doc, path } of pages) {
		const langs = languagePaths(path);
		const other = (['ru', 'sr'] as const).map((l) => `[${LANG_NAMES[l]}](${base}${langs[l]})`).join(', ');
		lines.push(`- [${doc.data.title}](${base}${path}): ${doc.data.description ?? ''} Also in ${other}.`);
	}
	lines.push(ACCOUNT_STATS.replace('%s', base));
	lines.push('', '## Official news (newest first)');
	for (const n of news) {
		lines.push(`- ${n.data.date.toISOString().slice(0, 10)} [${n.data.title}](${n.data.sources[0].url})`);
	}
	lines.push(
		'',
		'## Source code',
		'',
		'- [Source code](https://github.com/Smolevich/alta-bankruptcy): the site repository on GitHub.',
		'',
		'## Full content',
		'',
		'- [Full website content](/llms-full.txt): Extended public website content in Markdown format.',
		'',
	);
	return new Response(lines.join('\n'), { headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
};
