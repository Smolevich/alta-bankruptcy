import type { APIRoute } from 'astro';
import { getCollection } from 'astro:content';
import { AUTHORS, LANGS, TITLE } from '../llms.mjs';
import { noindexPaths, pagePath } from '../sitemap-lastmod.mjs';

// The account-opening statistics page is served by the backend, it is not in the docs collection.
// It is in Russian only, so the Serbian section does not list it.
const ACCOUNT_STATS: Record<string, string> = {
	ru: '- [Опыт вкладчиков: где открывают счета](%s/account/stats): в каких банках Сербии вкладчикам ALTA открыли или не открыли счёт и что просили. Ответы самих вкладчиков, проверенные модератором; это не рейтинг и не правила банков. Обновляется с каждым ответом.',
	en: '- [Depositors’ experience: where accounts get opened](%s/account/stats): in which Serbian banks ALTA depositors got or were refused an account and what the bank asked for. Answers from depositors themselves, checked by a moderator; not a ranking and not bank rules. Updated with every answer. In Russian.',
};

const HEADINGS: Record<string, [string, string]> = {
	ru: ['Русский', 'Официальные новости (новые сверху)'],
	en: ['English', 'Official news (newest first)'],
	sr: ['Srpski', 'Zvanične vesti (najnovije prve)'],
};

const NOINDEX = noindexPaths('./src/content/docs');

// Built from content on every build, so it does not lag behind the pages.
export const GET: APIRoute = async ({ site }) => {
	const base = site!.origin;
	const docs = await getCollection('docs');
	const news = await getCollection('news');
	const lines = [
		`# ${TITLE}`,
		'',
		'> Open reference for depositors of ALTA bank (Serbia), especially those with more than EUR 50,000: up to EUR 50,000 is repaid by AOD, the rest goes through the bank bankruptcy. Every figure has a source. Languages: ru (default), en, sr (Latin); the pages below are listed in each of the three languages.',
		'',
		'### Authors and affiliation',
		'',
		AUTHORS,
	];
	for (const lang of LANGS) {
		const prefix = lang === 'ru' ? '' : `${lang}/`;
		const pages = docs
			// The main en and sr pages have ids 'en' and 'sr', without a slash; the Russian ones have no prefix.
			.filter((d) => (lang === 'ru' ? !/^(en|sr)(\/|$)/.test(d.id) : d.id === lang || d.id.startsWith(prefix)))
			.map((d) => ({ doc: d, path: pagePath(`${d.id === lang ? `${lang}/index` : d.id}.mdx`) }))
			.filter(({ path }) => !NOINDEX.has(path))
			.sort((a, b) => a.doc.id.localeCompare(b.doc.id));
		const items = news
			.filter((n) => n.id.startsWith(`${lang}/`))
			.sort((a, b) => b.data.date.getTime() - a.data.date.getTime());
		lines.push('', `## ${HEADINGS[lang][0]}`);
		for (const { doc, path } of pages) {
			lines.push(`- [${doc.data.title}](${base}${path}): ${doc.data.description ?? ''}`);
		}
		if (ACCOUNT_STATS[lang]) lines.push(ACCOUNT_STATS[lang].replace('%s', base));
		lines.push('', `### ${HEADINGS[lang][1]}`);
		for (const n of items) {
			lines.push(`- ${n.data.date.toISOString().slice(0, 10)} [${n.data.title}](${n.data.sources[0].url})`);
		}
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
