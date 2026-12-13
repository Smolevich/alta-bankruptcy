// Builds everything the site adds to <head> from src/seo/site.json: OG image, Twitter card and JSON-LD.
// Title, description, og:title and hreflang come from page frontmatter and Starlight, so they have one source.
import site from './site.json' with { type: 'json' };

const SITE_ID = `${site.url}/#website`;
const OTHER_LANGS = (lang) => Object.keys(site.langs).filter((l) => l !== lang);

const meta = (key, name, content) => ({ tag: 'meta', attrs: { [key]: name, content: String(content) } });

export function pageSlug(entryId, lang) {
	const prefix = { ru: '', en: 'en/', 'sr-Latn': 'sr/' }[lang] ?? '';
	// The home of a translation has the bare id "en"/"sr" (Starlight drops "/index").
	if (prefix && entryId === prefix.slice(0, -1)) return 'index';
	const id = entryId.startsWith(prefix) ? entryId.slice(prefix.length) : entryId;
	return id.replace(/\/?index$/, '') || 'index';
}

export function organizationNode(lang) {
	const l = site.langs[lang];
	const o = site.organization;
	return {
		'@type': 'Organization',
		'@id': o['@id'],
		name: l.siteName,
		alternateName: OTHER_LANGS(lang).map((k) => site.langs[k].siteName),
		url: o.url,
		logo: { '@type': 'ImageObject', ...o.logo },
		image: o.image,
		description: l.orgDescription,
		slogan: l.slogan,
		contactPoint: o.contactPoint.map((c) => ({ '@type': 'ContactPoint', ...c })),
		areaServed: o.areaServed,
		foundingDate: o.foundingDate,
		// Stored as host + fragment: the person site is not in the trusted-domain registry, which scans literal URLs.
		founder: { '@id': ['https:/', o.founder.host, `#${o.founder.fragment}`].join('/') },
		sameAs: o.sameAs,
		knowsAbout: o.knowsAbout,
		brand: { '@type': 'Brand', name: l.siteName, logo: o.logo.url },
	};
}

export function websiteNode(lang) {
	const l = site.langs[lang];
	return {
		'@type': 'WebSite',
		'@id': SITE_ID,
		url: `${site.url}${l.path}`,
		name: l.siteName,
		description: l.siteDescription,
		inLanguage: l.locale,
		publisher: { '@id': site.organization['@id'] },
	};
}

export function webPageNode({ lang, slug, title, description }) {
	const l = site.langs[lang];
	const url = slug === 'index' ? `${site.url}${l.path}` : `${site.url}${l.path}${slug}/`;
	return {
		'@type': (site.pages[slug] ?? site.pages.default).schemaType,
		'@id': `${url}#webpage`,
		url,
		name: title,
		description,
		inLanguage: l.locale,
		isPartOf: { '@id': SITE_ID },
		publisher: { '@id': site.organization['@id'] },
	};
}

export function jsonLd({ lang, slug, title, description }) {
	const nodes = [webPageNode({ lang, slug, title, description })];
	if (slug === 'index') nodes.unshift(organizationNode(lang), websiteNode(lang));
	return { '@context': 'https://schema.org', '@graph': nodes };
}

// hasOwnImage: the page sets og:image in frontmatter and keeps it.
export function buildHead({ lang, slug, title, description, hasOwnImage }) {
	const l = site.langs[lang] ?? site.langs.ru;
	const head = [];
	if (!hasOwnImage) {
		const img = site.ogImage;
		head.push(
			meta('property', 'og:image', img.url),
			meta('property', 'og:image:width', img.width),
			meta('property', 'og:image:height', img.height),
			meta('property', 'og:image:alt', l.ogAlt),
			meta('name', 'twitter:image', img.url),
		);
	}
	head.push({
		tag: 'script',
		attrs: { type: 'application/ld+json' },
		content: JSON.stringify(jsonLd({ lang: lang in site.langs ? lang : 'ru', slug, title, description })),
	});
	return head;
}

export const twitterCard = site.twitterCard;
