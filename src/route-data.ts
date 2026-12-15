import { defineRouteMiddleware } from '@astrojs/starlight/route-data';
import { getCollection } from 'astro:content';
import { buildHead, fixOpenGraph, modernizeFavicon, pageSlug, pageUrl, twitterCard, twitterFromOpenGraph } from './seo/head.mjs';
import { markdownLink } from './markdown-mirrors.mjs';

// Ids of existing pages, so og:locale:alternate names only translations that really exist.
let docIds: Promise<Set<string>> | undefined;
const loadDocIds = () => (docIds ??= getCollection('docs').then((all) => new Set(all.map((e) => e.id))));

// All site-level SEO values live in src/seo/site.json (docs/seo-site-json.md).
// Starlight links the site title to "/en" and "/sr"; the server answers those with a 307 to the
// slash form, so every crawl of a translated page walks into a redirect.
export const onRequest = defineRouteMiddleware(async (context) => {
	const route = context.locals.starlightRoute;
	if (!route.siteTitleHref.endsWith('/')) route.siteTitleHref += '/';

	// Default preview image; a page that sets its own og:image in frontmatter keeps it.
	const hasOwnImage = route.head.some((h) => h.tag === 'meta' && h.attrs?.property === 'og:image');
	// The 404 page is not indexable, so it gets no robots standard either.
	const hasOwnRobots = route.entry.id === '404' || route.head.some((h) => h.tag === 'meta' && h.attrs?.name === 'robots');
	const { title, description } = route.entry.data as { title: string; description?: string };
	const slug = pageSlug(route.entry.id, route.lang);
	route.head.push(...buildHead({ lang: route.lang, slug, title, description, hasOwnImage, hasOwnRobots }));
	const ids = await loadDocIds();
	fixOpenGraph(route.head, { lang: route.lang, slug, hasEntry: (id: string) => ids.has(id) });
	// A Markdown twin only for pages search engines may index: not the 404, not a noindex page.
	const closed = route.head.some((h) => h.tag === 'meta' && h.attrs?.name === 'robots' && String(h.attrs.content).includes('noindex'));
	if (route.entry.id !== '404' && !closed) route.head.push(markdownLink(pageUrl(route.lang, slug)));
	// The generator tags advertise the exact Astro and Starlight versions and nothing reads them.
	route.head = route.head.filter((h) => !(h.tag === 'meta' && h.attrs?.name === 'generator'));
	// Starlight adds <link rel="sitemap">; the sitemap is announced in robots.txt only, the same way on every site.
	route.head = route.head.filter((h) => !(h.tag === 'link' && h.attrs?.rel === 'sitemap'));
	modernizeFavicon(route.head);
	const card = route.head.find((h) => h.tag === 'meta' && h.attrs?.name === 'twitter:card');
	if (card?.attrs) card.attrs.content = twitterCard;
	else route.head.push({ tag: 'meta', attrs: { name: 'twitter:card', content: twitterCard } });
	route.head = twitterFromOpenGraph(route.head);
});
