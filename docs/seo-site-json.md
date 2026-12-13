# One parameter file per site: `src/seo/site.json`

All site-level SEO values live in `src/seo/site.json`; nothing else in the repo repeats them by hand.

| Block | What it sets |
|---|---|
| `url`, `verification` | site origin, Bing verification tag |
| `ogImage`, `twitterCard` | `og:image` (+ width/height), `twitter:image`, `twitter:card` |
| `langs.<ru, en, sr-Latn>` | per language: path, locale, site name, site description, organization description, slogan, `og:image:alt` |
| `organization` | JSON-LD `Organization` (id, logo, contact points, `areaServed`, founder, `sameAs`, `knowsAbout`) |
| `pages` | JSON-LD type per page slug (`default` is `WebPage`, news and cases are `CollectionPage`) |

Generation: `src/route-data.ts` (Starlight route middleware) calls `src/seo/head.mjs`, which builds the head tags
and the JSON-LD `@graph`. `astro.config.mjs` is not touched. Home pages (`/`, `/en/`, `/sr/`) get `Organization`,
`WebSite` and `WebPage`; inner pages get `WebPage`. A page with its own `og:image` in frontmatter keeps it.

Page title, description, `og:title` and hreflang are not in the file: they come from the page frontmatter and Starlight,
so they have one source. The site title and description in `astro.config.mjs` are still written there by hand;
the test checks they match the file.

Decisions: the organization belongs to the person only (founder is the person node `#person` on smolevich.com, kept in the file as host + fragment because that domain is not in the trusted-domain registry, no `parentOrganization`),
no email, no phone, `areaServed` is Serbia and Worldwide.

## Test

```
npm run build
node --test src/seo/site.test.mjs
```

It checks that `astro.config.mjs` matches the file, the size of `public/og.png`, slugs, the Organization shape and the
built `dist/` pages. It is not wired into CI on purpose: a new CI step or `package.json` script falls under CODEOWNERS
(needs `--admin` to merge). To add it later, extend `test:scripts` with `src/seo/*.test.mjs`.

To change a value, edit `site.json`, rebuild and run the test.
