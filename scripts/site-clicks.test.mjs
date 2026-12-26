import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { BUTTONS } from '../src/lib/click-names.mjs';
import { analyticsDictionary, classifyClick, joinLabels, questionsOf } from '../src/lib/site-clicks.mjs';

const PAGE = 'https://alta.smolevich.com/bank/';

test('a link to a form is the goal, in every language', () => {
  assert.deepEqual(classifyClick('/account', PAGE), { event: 'form_opened', detail: 'account', goal: true });
  assert.deepEqual(classifyClick('/en/voprosy-aod/', PAGE), { event: 'form_opened', detail: 'aod_question', goal: true });
  assert.deepEqual(classifyClick('/sr/predlozheniya/?type=case', PAGE), { event: 'form_opened', detail: 'case', goal: true });
  assert.deepEqual(classifyClick('/predlozheniya/', PAGE), { event: 'form_opened', detail: 'proposal', goal: true });
});

test('the stats page and ordinary pages are not clicks the counter records', () => {
  assert.equal(classifyClick('/account/stats', PAGE), null);
  assert.equal(classifyClick('/en/bank/', PAGE), null);
  assert.equal(classifyClick('mailto:x@example.org', PAGE), null);
});

test('documents and other sites', () => {
  assert.deepEqual(classifyClick('/docs/aod-2026-11-03.pdf', PAGE), { event: 'doc_opened', detail: 'pdf', goal: false });
  assert.deepEqual(classifyClick('https://www.nbs.rs/sr_RS/', PAGE), { event: 'source_opened', detail: 'nbs.rs', goal: false });
  // A host past the 32 characters the counter keeps loses its subdomains, not its tail.
  assert.equal(classifyClick('https://slgl.pravno-informacioni-sistem.rs/x', PAGE).detail, 'pravno-informacioni-sistem.rs');
});

test('the dictionary names every event and the goal', () => {
  const { events } = analyticsDictionary();
  assert.deepEqual(events.map((e) => e.event), [
    'form_opened', 'link_clicked_header', 'link_clicked_page', 'link_clicked_footer', 'button_clicked',
    'question_opened', 'doc_opened', 'source_opened', 'email_link_clicked',
  ]);
  assert.deepEqual(events.filter((e) => e.group === 'goal').map((e) => e.event), ['form_opened']);
});

test('a label is keyed by the detail as the counter stores it, cut to 32 characters', () => {
  const { events } = analyticsDictionary({ targets: [['anchor.gazette-notice-of-the-bankruptcy', 'Объявление']] });
  const links = events.find((e) => e.event === 'link_clicked_page').details;
  assert.equal(links['anchor.gazette-notice-of-the-ban'], 'Объявление');
});

test('questions are read from both <details> and <Faq> items', () => {
  const mdx = '<details class="x" id="a-1">\n<summary>Первый</summary>\n\n  { id: "b-2", q: "Второй \\"с кавычками\\"?", a: "…" }';
  assert.deepEqual(questionsOf(mdx).map(([id]) => id), ['a-1', 'b-2']);
});

test('every expandable block in the content has an id, so its click has a name', () => {
  const dir = new URL('../src/content/docs/', import.meta.url);
  const unnamed = readdirSync(dir, { recursive: true })
    .filter((file) => file.endsWith('.mdx'))
    .flatMap((file) => [...readFileSync(new URL(file, dir), 'utf8').matchAll(/<details(?![^>]*\sid=)[^>]*>/g)].map(() => file));
  assert.deepEqual(unnamed, []);
});

test('every button of the components has a name', () => {
  const dir = new URL('../src/components/', import.meta.url);
  const known = BUTTONS.map(([selector]) => selector).join(' ');
  const unnamed = readdirSync(dir)
    .filter((file) => file.endsWith('.astro'))
    .flatMap((file) => [...readFileSync(new URL(file, dir), 'utf8').matchAll(/<button\b[^>]*>/g)].map(([tag]) => tag))
    .filter((tag) => {
      const classes = (tag.match(/class="([^"]+)"/)?.[1] ?? '').split(' ').filter(Boolean);
      const attributes = [...tag.matchAll(/\sdata-[a-z]+(?:="[a-z]+")?/g)].map(([a]) => a.trim());
      return !classes.some((c) => known.includes(`.${c}`)) && !attributes.some((a) => known.includes(`[${a.split('="$')[0]}`));
    });
  assert.deepEqual(unnamed, []);
});

test('an anchor two pages share keeps both labels', () => {
  assert.deepEqual(joinLabels([['anchor.now', 'Сроки'], ['anchor.now', 'Выписки'], ['anchor.now', 'Сроки']]), [['anchor.now', 'Сроки / Выписки']]);
});

test('the PDF put together in the browser is a document', () => {
  assert.deepEqual(classifyClick('blob:https://alta.smolevich.com/6f1c', PAGE), { event: 'doc_opened', detail: 'filled-form', goal: false });
});
