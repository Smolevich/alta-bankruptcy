import { test } from 'node:test';
import assert from 'node:assert/strict';
import { analyticsDictionary, classifyClick } from '../src/lib/site-clicks.mjs';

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
  assert.deepEqual(analyticsDictionary.events.map((e) => e.event), ['form_opened', 'doc_opened', 'source_opened']);
  assert.deepEqual(analyticsDictionary.events.filter((e) => e.group === 'goal').map((e) => e.event), ['form_opened']);
});
