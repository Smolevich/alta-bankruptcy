import { defineRouteMiddleware } from '@astrojs/starlight/route-data';
import { buildHead, modernizeFavicon, pageSlug, twitterCard } from './seo/head.mjs';

// All site-level SEO values live in src/seo/site.json (docs/seo-site-json.md).
// Starlight links the site title to "/en" and "/sr"; the server answers those with a 307 to the
// slash form, so every crawl of a translated page walks into a redirect.
export const onRequest = defineRouteMiddleware((context) => {
	const route = context.locals.starlightRoute;
	if (!route.siteTitleHref.endsWith('/')) route.siteTitleHref += '/';

	// Default preview image; a page that sets its own og:image in frontmatter keeps it.
	const hasOwnImage = route.head.some((h) => h.tag === 'meta' && h.attrs?.property === 'og:image');
	// The 404 page is not indexable, so it gets no robots standard either.
	const hasOwnRobots = route.entry.id === '404' || route.head.some((h) => h.tag === 'meta' && h.attrs?.name === 'robots');
	const { title, description } = route.entry.data as { title: string; description?: string };
	route.head.push(
		...buildHead({ lang: route.lang, slug: pageSlug(route.entry.id, route.lang), title, description, hasOwnImage, hasOwnRobots }),
	);
	modernizeFavicon(route.head);
	const card = route.head.find((h) => h.tag === 'meta' && h.attrs?.name === 'twitter:card');
	if (card?.attrs) card.attrs.content = twitterCard;
	else route.head.push({ tag: 'meta', attrs: { name: 'twitter:card', content: twitterCard } });
});
