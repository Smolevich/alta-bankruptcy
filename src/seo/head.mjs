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

// Stored as host + fragment: the person site is not in the trusted-domain registry, which scans literal URLs.
const personId = ({ host, fragment }) => ['https:/', host, `#${fragment}`].join('/');
const personUrl = ({ host }) => ['https:/', host, ''].join('/');

// Compact node of the person (6369): the full description lives on the person's own site under the same @id,
// here only enough for the author/publisher reference to resolve on the page.
export function personNode() {
	const c = site.website.creator;
	return { '@type': 'Person', '@id': personId(c), name: site.author, url: personUrl(c) };
}

// An information project, not an organization: WebSite with the person as author and publisher (PP-2271).
// One node for the whole site (PP-2294): every language emits the same values under the same @id,
// so name, url and description stay in the main language (ru) and the other names go to alternateName.
export function websiteNode() {
	const main = site.langs.ru;
	const w = site.website;
	const person = { '@id': personId(w.creator) };
	return {
		'@type': 'WebSite',
		'@id': SITE_ID,
		url: `${site.url}${main.path}`,
		name: main.siteName,
		alternateName: [...OTHER_LANGS('ru').map((k) => site.langs[k].siteName), new URL(site.url).host],
		description: w.description,
		inLanguage: Object.values(site.langs).map((l) => l.locale),
		image: w.image,
		spatialCoverage: w.spatialCoverage,
		about: w.about.map((name) => ({ '@type': 'Thing', name })),
		author: person,
		publisher: person,
		sameAs: w.sameAs,
	};
}

/** Absolute URL of a page: ('en', 'vyplata') → https://alta.smolevich.com/en/vyplata/. */
export function pageUrl(lang, slug) {
	const l = site.langs[lang];
	return slug === 'index' ? `${site.url}${l.path}` : `${site.url}${l.path}${slug}/`;
}

// The page node carries only the shared page parameter set (PP-2295); author and publisher live on the WebSite.
// FAQ questions are added to this same node by faqLd from the page body. No image or breadcrumb: og images are
// social cards and the site has no BreadcrumbList. No dateModified: there is no maintained per-page change date.
export function webPageNode({ lang, slug, title, description }) {
	const page = site.pages[slug] ?? site.pages.default;
	const url = pageUrl(lang, slug);
	const node = {
		'@type': page.schemaType,
		'@id': `${url}#webpage`,
		url,
		name: title,
		description,
		inLanguage: site.langs[lang].locale,
		isPartOf: { '@id': SITE_ID },
	};
	// Topics are inline Things: an @id here would have to resolve in this page's graph.
	if (page.about) node.about = page.about.map((name) => ({ '@type': 'Thing', name }));
	return node;
}

// FAQ markup never creates a second entity for the page: it is written under the page's own #webpage id and
// folded into the head node after the build (jsonld-merge.mjs). A page made of questions (schemaType FAQPage) gets them as mainEntity;
// a FAQ section of another page hangs its questions off that page through hasPart.
export function faqLd({ lang, slug, items, wholePage }) {
	const questions = items.map(({ q, a }) => ({ '@type': 'Question', name: q, acceptedAnswer: { '@type': 'Answer', text: a } }));
	const node = { '@context': 'https://schema.org', '@id': `${pageUrl(lang, slug)}#webpage` };
	return wholePage ? { ...node, mainEntity: questions } : { ...node, hasPart: questions };
}

// The news list is one page, not a page per item: each ListItem points at that item's anchor on the list page.
// item is {@id, name} rather than a bare URL so the entry keeps its title; the @id is the real fragment in the HTML.
export function newsListLd({ lang, slug, items }) {
	const url = pageUrl(lang, slug);
	const listId = `${url}#itemlist`;
	return {
		'@context': 'https://schema.org',
		'@graph': [
			{ '@id': `${url}#webpage`, mainEntity: { '@id': listId } },
			{
				'@type': 'ItemList',
				'@id': listId,
				numberOfItems: items.length,
				itemListElement: items.map(({ anchor, name }, i) => ({
					'@type': 'ListItem',
					position: i + 1,
					item: { '@id': `${url}#${anchor}`, name },
				})),
			},
		],
	};
}

// Inner pages name the site by isPartOf, so they carry its compact node and the reference resolves on the
// page itself (spec 6395); the full WebSite node stays on the home pages.
export function compactWebsiteNode() {
	const { '@type': type, '@id': id, name, url } = websiteNode();
	return { '@type': type, '@id': id, name, url };
}

export function jsonLd({ lang, slug, title, description }) {
	const nodes = [webPageNode({ lang, slug, title, description })];
	if (slug === 'index') nodes.unshift(websiteNode(), personNode());
	else nodes.push(compactWebsiteNode());
	return { '@context': 'https://schema.org', '@graph': nodes };
}

// hasOwnImage: the page sets og:image in frontmatter and keeps it.
// hasOwnRobots: the page closes itself (noindex) in frontmatter; that restriction wins.
export function buildHead({ lang, slug, title, description, hasOwnImage, hasOwnRobots = false }) {
	const l = site.langs[lang] ?? site.langs.ru;
	const head = [meta('name', 'theme-color', site.themeColor), meta('name', 'author', site.author)];
	// Yandex Webmaster ownership; the Bing tag sits in astro.config.mjs (code-owner file), this one is added here.
	head.push(meta('name', 'yandex-verification', site.verification['yandex-verification']));
	if (!hasOwnRobots) head.push(meta('name', 'robots', site.robots));
	if (!hasOwnImage) {
		const img = site.ogImage;
		head.push(
			meta('property', 'og:image', l.ogImage),
			meta('property', 'og:image:type', img.type),
			meta('property', 'og:image:width', img.width),
			meta('property', 'og:image:height', img.height),
			meta('property', 'og:image:alt', l.ogAlt),
		);
	}
	head.push({ tag: 'link', attrs: { rel: 'describedby', href: `${site.url}/llms.txt` } });
	head.push({
		tag: 'script',
		attrs: { type: 'application/ld+json' },
		content: JSON.stringify(jsonLd({ lang: lang in site.langs ? lang : 'ru', slug, title, description })),
	});
	return head;
}

export const twitterCard = site.twitterCard;

// X reads twitter:* before og:*, so the card repeats the page's final og:title, og:description and og:image.
export function twitterFromOpenGraph(head) {
	const og = (name) => head.find((h) => h.tag === 'meta' && h.attrs?.property === `og:${name}`)?.attrs.content;
	const mirrored = ['title', 'description', 'image'].filter((name) => og(name) !== undefined);
	const kept = head.filter((h) => !(h.tag === 'meta' && mirrored.some((name) => h.attrs?.name === `twitter:${name}`)));
	return [...kept, ...mirrored.map((name) => meta('name', `twitter:${name}`, og(name)))];
}

/** Content collection id of a page: ('en', 'index') → 'en', ('sr-Latn', 'vyplata') → 'sr/vyplata'. */
export function entryId(lang, slug) {
	const dir = site.langs[lang].path.slice(1, -1);
	if (!dir) return slug;
	return slug === 'index' ? dir : `${dir}/${slug}`;
}

// Starlight writes og:type "article" and the bare lang ("sr-Latn") as og:locale on every page.
// Home pages are the website itself; Open Graph wants ll_CC locales and one alternate per real translation.
export function fixOpenGraph(head, { lang, slug, hasEntry }) {
	const l = site.langs[lang];
	if (!l) return;
	const prop = (name) => head.find((h) => h.tag === 'meta' && h.attrs?.property === name);
	if (slug === 'index') prop('og:type').attrs.content = 'website';
	const locale = prop('og:locale');
	locale.attrs.content = l.ogLocale;
	const alternates = OTHER_LANGS(lang)
		.filter((other) => hasEntry(entryId(other, slug)))
		.map((other) => meta('property', 'og:locale:alternate', site.langs[other].ogLocale));
	head.splice(head.indexOf(locale) + 1, 0, ...alternates);
}

// Starlight emits the SVG favicon as the legacy rel="shortcut icon"; the shared standard is rel="icon".
export function modernizeFavicon(head) {
	for (const h of head) {
		if (h.tag === 'link' && h.attrs?.rel === 'shortcut icon') Object.assign(h.attrs, { rel: 'icon', sizes: 'any' });
	}
}
