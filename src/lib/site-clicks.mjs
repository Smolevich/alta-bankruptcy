// Which clicks the own visit counter records, read from the link itself: no markup
// in the content is needed, and a new link to a form is counted without an edit here.
//
// - form_opened (goal): a link to one of the forms — the account report (/account), a
//   question to AOD (/voprosy-aod/), a material proposal or a case (/predlozheniya/).
//   The submission itself is counted by the backend; this is the step before it.
// - doc_opened: a document from public/docs/ (PDF).
// - source_opened: a link to another site — official sources, mostly; the detail is the
//   domain.
//
// The counter keeps a detail of up to 32 characters of [a-z0-9_.-].

import { BLOCKS, BUTTONS, LINKS, LANGUAGES } from './click-names.mjs';

const LANG_PREFIX = /^\/(en|sr)(?=\/)/;

const FORMS = {
  account: 'account',
  'voprosy-aod': 'aod_question',
  predlozheniya: 'proposal',
};

// The same cut as in all-clicks.ts, which node cannot import: a click-dictionary key has to equal
// what the counter stored.
const toDetail = (value) => value.toLowerCase().replace(/[^a-z0-9_.-]+/g, '-').slice(0, 32);

/** The domain as a click detail: without www; a host too long for 32 characters keeps
 *  its last two labels (slgl.pravno-informacioni-sistem.rs → pravno-informacioni-sistem.rs). */
export function domainDetail(hostname) {
  const host = hostname.replace(/^www\./, '').toLowerCase();
  if (host.length <= 32) return host;
  return host.split('.').slice(-2).join('.').slice(0, 32);
}

/** @returns {{ event: string, detail: string, goal: boolean } | null} */
export function classifyClick(href, pageUrl) {
  let target;
  try {
    target = new URL(href, pageUrl);
  } catch {
    return null;
  }
  // The PDF the form editor has just put together in the browser.
  if (target.protocol === 'blob:') return { event: 'doc_opened', detail: 'filled-form', goal: false };
  if (target.protocol !== 'http:' && target.protocol !== 'https:') return null;
  const page = new URL(pageUrl);

  if (target.hostname !== page.hostname) {
    return { event: 'source_opened', detail: domainDetail(target.hostname), goal: false };
  }
  const path = target.pathname.replace(LANG_PREFIX, '');
  if (path.endsWith('.pdf') || path.startsWith('/docs/')) {
    return { event: 'doc_opened', detail: 'pdf', goal: false };
  }
  const first = path.split('/').filter(Boolean)[0] ?? '';
  const rest = path.split('/').filter(Boolean).slice(1);
  if (first in FORMS && rest.length === 0) {
    const form = first === 'predlozheniya' && target.searchParams.get('type') === 'case' ? 'case' : FORMS[first];
    return { event: 'form_opened', detail: form, goal: true };
  }
  return null;
}

const PLACES = { header: 'в шапке', page: 'на странице', footer: 'в подвале' };

/** The questions of a page: <details id> with its summary and the items of a <Faq>.
 *  @param {string} mdx @returns {[id: string, label: string][]} */
export function questionsOf(mdx) {
  const blocks = [...mdx.matchAll(/<details[^>]*\sid="([^"]+)"[^>]*>\s*<summary[^>]*>([^<]+)<\/summary>/g)];
  const items = [...mdx.matchAll(/\bid: ["']([^"']+)["'], q: (["'])((?:(?!\2)[^\\]|\\.)*)\2/g)];
  return [...blocks.map(([, id, label]) => [id, label.trim()]), ...items.map(([, id, , label]) => [id, label])];
}

/** Anchors standing before a paragraph, labelled with the bold words that open it.
 *  @param {string} mdx @returns {[id: string, label: string][]} */
export function anchorsOf(mdx) {
  return [...mdx.matchAll(/<span id="([^"]+)"><\/span>\s*\*\*([^*]+)\*\*/g)].map(([, id, label]) => [id, label.replace(/[.:]$/, '')]);
}

/** Labels for a detail that several pages share (an anchor `#now`), all of them in one line.
 *  @param {[string, string][]} pairs @returns {[string, string][]} */
export function joinLabels(pairs) {
  const labels = new Map();
  for (const [name, label] of pairs) labels.set(name, (labels.get(name) ?? new Set()).add(label));
  return [...labels].map(([name, set]) => [name, [...set].join(' / ')]);
}

/** The click dictionary the dashboard reads (src/pages/analytics-events.json.ts). `targets` names
 *  where links lead, `questions` the expandable blocks, both by the id in the address or markup.
 *  @param {{ targets?: [string, string][], questions?: [string, string][] }} [content] */
export function analyticsDictionary({ targets = [], questions = [] } = {}) {
  const details = (pairs) => Object.fromEntries(pairs.map(([name, label]) => [toDetail(name), label]));
  const links = details([['home', 'Главная'], ...LINKS.map(([, name, label]) => [name, label]), ...LANGUAGES, ...targets]);
  return {
    version: 1,
    goal: { label: 'Открыли форму' },
    events: [
      {
        event: 'form_opened',
        label: 'Форма',
        group: 'goal',
        details: {
          account: 'опыт открытия счёта',
          aod_question: 'вопрос в АОД',
          proposal: 'предложить материал',
          case: 'рассказать о своём деле',
        },
      },
      ...Object.entries(PLACES).map(([place, label]) => ({
        event: `link_clicked_${place}`,
        label: `Ссылка ${label}`,
        group: 'nav',
        details: links,
      })),
      { event: 'button_clicked', label: 'Кнопка', group: 'engage', details: details(BUTTONS.map(([, name, label]) => [name, label])) },
      {
        event: 'question_opened',
        label: 'Раскрыли вопрос или блок',
        group: 'engage',
        details: details([...BLOCKS.map(([, name, label]) => [name, label]), ...questions]),
      },
      { event: 'doc_opened', label: 'Документ (PDF)', group: 'engage', details: { pdf: 'с сайта', 'filled-form': 'заполненный бланк' } },
      { event: 'source_opened', label: 'Источник на другом сайте', group: 'external' },
      { event: 'email_link_clicked', label: 'Почта', group: 'external', details: PLACES },
    ],
  };
}
