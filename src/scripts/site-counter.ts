// The own visit counter (the LaVioLab site template on the analytics.smolevich.com
// dashboard): once per tab, where the visit came from; then the clicks src/lib/site-clicks.mjs
// recognises, and every other link, button and opened question (all-clicks.ts). No cookie, no IP; the collector is a Cloudflare Worker on this domain
// (/api/arrival), so the site CSP (`connect-src 'self'`) lets it through. docs/privacy.md.
import { installAllClicks } from '../lib/all-clicks';
import { nameClicks } from '../lib/click-names.mjs';
import { classifyClick } from '../lib/site-clicks.mjs';
import { sendSiteEvent, sendTrafficBeacon } from '../lib/traffic-beacon';

sendTrafficBeacon();

document.addEventListener(
  'click',
  (e) => {
    if (e.button !== 0) return;
    const anchor = (e.target as Element | null)?.closest?.('a[href]');
    if (!anchor) return;
    const click = classifyClick(anchor.getAttribute('href') ?? '', location.href);
    if (!click) return;
    sendSiteEvent(click.event, { placement: click.detail }, e.isTrusted, click.goal);
  },
  { capture: true },
);

nameClicks();
installAllClicks(sendSiteEvent, {
  header: 'header.header',
  footer: 'footer',
  locales: ['en', 'sr'],
  skip: (el) => el instanceof HTMLAnchorElement && classifyClick(el.getAttribute('href') ?? '', location.href) !== null,
});
