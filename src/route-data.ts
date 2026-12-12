import { defineRouteMiddleware } from '@astrojs/starlight/route-data';

const OG_IMAGE = 'https://alta.smolevich.com/og.png';
const OG_ALT: Record<string, string> = {
	ru: 'Вкладчики ALTA: что дальше. Страховая выплата, требование сверх 50 000 € и сроки',
	en: 'ALTA depositors: what’s next. Insurance payout, claim above €50,000 and deadlines',
	'sr-Latn': 'Štediše ALTA banke: šta dalje. Isplata osiguranog iznosa, potraživanje iznad 50.000 € i rokovi',
};

// Starlight links the site title to "/en" and "/sr"; the server answers those with a 307 to the
// slash form, so every crawl of a translated page walks into a redirect.
export const onRequest = defineRouteMiddleware((context) => {
	const route = context.locals.starlightRoute;
	if (!route.siteTitleHref.endsWith('/')) route.siteTitleHref += '/';

	// Default preview image; a page that sets its own og:image in frontmatter keeps it.
	const hasOwn = route.head.some((h) => h.tag === 'meta' && h.attrs?.property === 'og:image');
	if (hasOwn) return;
	const alt = OG_ALT[route.lang] ?? OG_ALT.ru;
	const meta = (key: 'property' | 'name', name: string, content: string) => ({ tag: 'meta' as const, attrs: { [key]: name, content } });
	route.head.push(
		meta('property', 'og:image', OG_IMAGE),
		meta('property', 'og:image:width', '1200'),
		meta('property', 'og:image:height', '630'),
		meta('property', 'og:image:alt', alt),
		meta('name', 'twitter:image', OG_IMAGE),
	);
	const card = route.head.find((h) => h.tag === 'meta' && h.attrs?.name === 'twitter:card');
	if (card?.attrs) card.attrs.content = 'summary_large_image';
	else route.head.push(meta('name', 'twitter:card', 'summary_large_image'));
});
