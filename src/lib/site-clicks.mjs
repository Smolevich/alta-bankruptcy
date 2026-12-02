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

const LANG_PREFIX = /^\/(en|sr)(?=\/)/;

const FORMS = {
  account: 'account',
  'voprosy-aod': 'aod_question',
  predlozheniya: 'proposal',
};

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

/** The click dictionary the dashboard reads (src/pages/analytics-events.json.ts). */
export const analyticsDictionary = {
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
    { event: 'doc_opened', label: 'Документ (PDF)', group: 'engage' },
    { event: 'source_opened', label: 'Источник на другом сайте', group: 'external' },
  ],
};
