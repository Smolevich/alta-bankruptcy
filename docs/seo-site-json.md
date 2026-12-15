# One parameter file per site: `src/seo/site.json`

All site-level SEO values live in `src/seo/site.json`; nothing else in the repo repeats them by hand.

| Block | What it sets |
|---|---|
| `url`, `verification` | site origin, Bing verification tag |
| `ogImage`, `twitterCard` | `og:image:type`, `og:image:width`, `og:image:height` shared by all languages, `twitter:card` |
| `langs.<ru, en, sr-Latn>` | per language: path, locale, `og:locale` (`ogLocale`, ll_CC), site name, site description, `og:image` (`ogImage`) and `og:image:alt` |
| `website` | JSON-LD `WebSite`: one `description` in the main language (permanent: no sums or dates), image, creator (written as `author` and `publisher`), `sameAs` (no source-code repos), `spatialCoverage`, `about` topics |
| `pages` | JSON-LD page node per slug: `schemaType` (`default` is `WebPage`, news and cases are `CollectionPage`, `pomoch` is `AboutPage`, `voprosy` is `FAQPage`) and `about`: the page's topics, only names from `website.about` |

Generation: `src/route-data.ts` (Starlight route middleware) calls `src/seo/head.mjs`, which builds the head tags
and the JSON-LD `@graph`. `astro.config.mjs` is not touched. Home pages (`/`, `/en/`, `/sr/`) get `WebSite`
and `WebPage`; inner pages get `WebPage`. `WebSite` is one node with the same `@id` and values in every language: `name`, `url`
and `description` in Russian, the en/sr names and the domain in `alternateName`, all locales in `inLanguage`; every
`WebPage.isPartOf` points to it (PP-2294). A page with its own `og:image` in frontmatter keeps it.

The page node (PP-2295) has only `@type`, `@id` (`<canonical>#webpage`), `url` (= canonical), `name` (frontmatter
title), `description` (frontmatter description), `inLanguage` (the page locale, a string), `isPartOf` and `about` (inline topics).
The `AboutPage` (`/pomoch/`) has no `about`: `isPartOf` already names the site, and an `@id` reference has to
resolve in the page's own graph, which has no `WebSite` node on inner pages. FAQ markup never creates a second entity for the page:
`Faq.astro` writes its questions under the page's own `#webpage` id, which JSON-LD merges with the head node. `/voprosy/`
(`schemaType` `FAQPage`) gets all questions of its seven sections as one `mainEntity` (`FaqPage.astro`, from the same
arrays the sections render); a FAQ section of another page (home, `trebovanie`) adds them as `hasPart`. No
`primaryImageOfPage` (og images are social cards), no `breadcrumb` (no BreadcrumbList), no `dateModified`.
`/account/stats` is rendered by the backend (`backend/src/`), not by this generator.

Open Graph: Starlight writes `og:title`, `og:description`, `og:url` (= canonical) and `og:site_name`; `fixOpenGraph`
sets `og:type` to `website` on home pages (`article` elsewhere), `og:locale` to `ru_RU`/`en_US`/`sr_RS` and adds one
`og:locale:alternate` per translation that exists in the docs collection. `twitter:image` stays `/og.png`.

Preview images (`public/og.png`, `og-en.png`, `og-sr.png`, 1200x630) are rendered from `tools/og-image/og.html` by
`tools/og-image/render.sh` (headless Chrome, PT Serif); the image texts match `ogAlt`.

Page title, description, `og:title` and hreflang are not in the file: they come from the page frontmatter and Starlight,
so they have one source. The site title and description in `astro.config.mjs` are still written there by hand;
the test checks they match the file.

Decisions: the site is an information project, so JSON-LD has a `WebSite`, not an `Organization` (review PP-2271).
Author and publisher are the person node `#person` on smolevich.com, kept in the file as host + fragment because that
domain is not in the trusted-domain registry; no `parentOrganization`, no email, no phone.

## Test

```
npm run build
node --test src/seo/site.test.mjs
```

It checks that `astro.config.mjs` matches the file, the type and size of each language's preview image, the Open Graph type and locales, slugs, the WebSite shape, the permanent description and the
built `dist/` pages. It is not wired into CI on purpose: a new CI step or `package.json` script falls under CODEOWNERS
(needs `--admin` to merge). To add it later, extend `test:scripts` with `src/seo/*.test.mjs`.

To change a value, edit `site.json`, rebuild and run the test.
