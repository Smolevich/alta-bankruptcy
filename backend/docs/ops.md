# Operations

## Links for the buttons on the write-up page

```
https://alta.smolevich.com/?s=<section id>&t=<section title, urlencoded>
https://alta.smolevich.com/account
https://alta.smolevich.com/account/stats
```

`s` is the id from `<h2 id="…">` (letters, digits, `_`, `-`, up to 40 characters;
anything else is dropped), `t` prefills the "Section" field, which the person can edit.
Links open in a new tab (`target="_blank" rel="noopener"`): the write-up lives in an
iframe and cannot send requests here itself.

## Moderation

Everything under `/admin/` requires the `ADMIN_TOKEN` (header
`Authorization: Bearer …`); `/admin/proposals` and the proposals admin page are also behind
Cloudflare Access (see «Admin page» below), so from the terminal only `/admin/suggestions` and
`/admin/accounts` are reachable with the token alone — the monitors use exactly those. Keep the token out of argv — curl reads the header from stdin:

```bash
# corrections; since — ISO in UTC, strictly after; status=new — not yet reviewed
printf 'Authorization: Bearer %s\n' "$ADMIN_TOKEN" | curl -fsS -H @- \
  'https://alta.smolevich.com/admin/suggestions?since=2026-10-31T00:00:00Z&status=new' | jq

# account reports
printf 'Authorization: Bearer %s\n' "$ADMIN_TOKEN" | curl -fsS -H @- \
  'https://alta.smolevich.com/admin/accounts?status=new' | jq

# change status: new, accepted, rejected, test, spam
printf 'Authorization: Bearer %s\n' "$ADMIN_TOKEN" | curl -fsS -H @- \
  -H 'Content-Type: application/json' -d '{"status":"accepted"}' \
  https://alta.smolevich.com/admin/accounts/7/status
```

A list response is `{"count": N, "items": [...]}`, ascending by `id`, up to 500 at a time.

- Correction: `{id, created_at, section_id, section_title, text, source, contact, ip_hash,
  user_agent_short, status}`. `contact` is never published — the form promises that.
- Report: `{id, created_at, bank, city, account_type, result, visit_date, residency,
  documents, comment, ip_hash, user_agent_short, status, branch}`. `account_type` is `personal`, `entrepreneur`
  or `both` (applied for both in one visit; the stats count it as personal and as ИП). `branch` is `null` for
  older reports without the field and when the person left it empty or chose
  «Не помню / не важно».

Only reports with status `accepted` make it into the stats and the public JSON.

## Material proposals (`/predlozheniya/`)

The working group suggests texts for the site and the `@altabank_closed` channel at
`https://alta.smolevich.com/predlozheniya/` (also `/en/predlozheniya/`, `/sr/predlozheniya/`). The
page is not in the menu or the sitemap and is sent with `noindex, nofollow` (meta and
`X-Robots-Tag`). It shows every proposal except `spam`: title, date, target, status, the editor's
links and comment; the text, document link and sources are collapsed. The author's name/contact
is never shown there — only in the admin API and the admin page.

**Formatted text.** The text field is a Tiptap editor (bold, italic, H2/H3, lists, quote, links);
without JavaScript it stays a plain textarea and the text becomes paragraphs. The server keeps only
p, br, strong, em, h2, h3, ul, ol, li, blockquote and a with an http(s) link (`richtext.py`, stdlib
`html.parser`: nh3 would change `pyproject.toml`/`uv.lock`, which need a CODEOWNERS review), and
counts the 50 000 limit in visible characters. Older proposals keep plain text (`text_format` empty).
Rebuilding the editor bundle: `cd backend/editor && npm ci && npm run build` (writes
`src/alta_feedback/static/richtext.js`; commit it).

**Admin page:** `https://alta.smolevich.com/predlozheniya/admin/` — sign in through Cloudflare
Access (the Access login page, one-time code to the admin's email; the session lasts 24 hours).
There is no token field. Filter by status, new count, and per proposal: status, review link,
publication link, editor comment, "Сохранить"; below, "Текст для публикации" — "Править текст" opens
the same editor over the editor's copy (`edited_text`), "Вернуть текст автора" clears it. The public
page shows `edited_text` when it is set; the author's text stays unchanged in `text`. «Выйти» ends the Access session.
Under Access a change (`POST`, `DELETE`) must come from our own page (`Sec-Fetch-Site: same-origin`,
else `Origin`/`Referer` host) and a `POST` must be `application/json`; Bearer requests are not checked.

How the sign-in works:

- The Access application `alta-admin` (Zero Trust → Access → Applications) covers only
  `alta.smolevich.com/predlozheniya/admin` and `alta.smolevich.com/admin/proposals` (with
  everything below them). The rest of the site, the forms and `/admin/suggestions`,
  `/admin/accounts` stay outside Access — the cloudflared ingress does not use Access for this host.
- Behind Access the service checks the `Cf-Access-Jwt-Assertion` header itself (`cf_access.py`):
  RS256 signature against the team keys (`https://<team>/cdn-cgi/access/certs`, cached for an hour,
  re-read on a new key id), `aud` of `alta-admin`, issuer, expiry, and the email in its own admin
  list. Settings: `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD` — defaults in `cf_access.DEFAULTS` (not
  secrets), an environment variable in `.env` overrides one; `ADMIN_EMAILS` (comma-separated) has no
  default and comes only from the `production` environment secret, written to `.env` by the deploy.
  An empty value turns the Access path off: only the Bearer token works and the admin page shows
  the token field again.
- The Bearer token keeps working for `/admin/proposals` when a request gets past Access.

**Add an admin** — two places, both needed:

1. Email into the `allow-owner` policy of the `alta-admin` Access application (dashboard, or API
   with the `cloudflare-family-cli` token: `PUT /accounts/<acc>/access/apps/<id>` with the whole
   application body — `PATCH` is not supported).
2. The same email into the `production` environment secret `ADMIN_EMAILS` (comma-separated), then
   run the backend deploy (`workflow_dispatch`).

Removing an admin is the reverse; removing them from the Access policy alone already locks them
out.

**From the terminal** — the Bearer `ADMIN_TOKEN` against the service on the server
(`http://127.0.0.1:8102`; from outside `/admin/proposals` is behind Access). How to read the token
from Vault and reach the server is in the private infra docs (`Smolevich/infra`, `docs/alta-bankruptcy-ops.md`). Never print the token; pass it on stdin.

```bash
# new proposals (status: new, in_review, needs_changes, approved, published, rejected, spam)
curl -fsS -H "Authorization: Bearer $ADMIN_TOKEN" "http://127.0.0.1:8102/admin/proposals?status=new" | jq

# change status, links and comment — any subset of the fields; "" clears a link or the comment
curl -fsS -H "Authorization: Bearer $ADMIN_TOKEN" -H "Content-Type: application/json" \
  -d '{"status":"needs_changes","comment":"Нужна ссылка на закон"}' http://127.0.0.1:8102/admin/proposals/12

# remove for good (test entries); "spam" hides it from the list instead
curl -fsS -H "Authorization: Bearer $ADMIN_TOKEN" -X DELETE http://127.0.0.1:8102/admin/proposals/12
```

An item: `{id, created_at, title, text, doc_url, sources: [...], target: site|channel|both,
contact, ip_hash, user_agent_short, status, review_url, published_url, comment, updated_at,
text_format, edited_text, text_html}` (`text_html` — the author's text as cleaned HTML). The POST also
takes `edited_text` (HTML, cleaned; `""` returns to the author's text).
`since` works as for the other lists. The form needs only a text up to 50 000 characters
or a document link (`https://` is added if missing). The title is optional (the start of the text is
used), the target defaults to `both`, sources are optional free text up to 20 000 characters in
total (split into lines/links only for display); the same rate limit
(5 an hour per IP hash) and honeypot as the correction form.

## Cases ("Картотека кейсов")

The proposals page has two tabs: «Материал» (`/predlozheniya/`) and «Мой кейс»
(`/predlozheniya/?type=case`, also `/en/…`, `/sr/…`). The case form posts multipart to
`/predlozheniya/case` and is protected like `/account`: honeypot, the proof-of-work checkbox
(`static/pow.js`, captions on the page language), 5 cases an hour per IP hash, plus a separate limit
of 30 files an hour per IP hash. Sources are optional for a case (required for a material). A
request without `Content-Length` gets 411, a body over 42 MB gets 413.

Files: up to 10 per case, each up to 10 MB, 40 MB together; JPG, PNG, HEIC or PDF by their first
bytes. Images are decoded and saved again with Pillow (EXIF and tails dropped, HEIC → JPEG, long
side ≤ 2560 px, ≤ 60 Mpx); a PDF is kept as is (it needs `%PDF-` and `%%EOF`) and is only ever served
as a download. They are written to `$DATA_DIR/case-files/<24 hex>.<ext>`; uploads stop when the disk
has less than 3 GB free or the folder reaches 5 GB (the form asks to send the case without files).

Visibility: `status` is `new`, `accepted`, `rejected`, `test` or `spam`; `published` puts an accepted
case into the feed; `files_published` additionally shows its photos/PDFs there. Until both apply a
file is served only by the admin route, which is behind Access like the rest of `/admin/proposals`.
`/api/cases/files/<name>` answers 404 otherwise and sends `Cache-Control: no-cache`, so Cloudflare
does not keep an unpublished file.

The admin page `/predlozheniya/admin/?type=case` (or the «Тип» switch) shows category, texts,
contact, previews of the files (fetched with the same sign-in), status, both flags, the author's
link (clear it to hide it) and a private comment; «Удалить» removes the case with its files.

```bash
# list (statuses as above), then mark a test entry (on the server, as above)
curl -fsS -H "Authorization: Bearer $ADMIN_TOKEN" "http://127.0.0.1:8102/admin/proposals/cases?status=new" | jq
curl -fsS -H "Authorization: Bearer $ADMIN_TOKEN" -H "Content-Type: application/json" \
  -d '{"status":"test"}' http://127.0.0.1:8102/admin/proposals/cases/1
```

An item: `{id, created_at, category, summary, filed, result, event_date, sources, own_url, contact,
ip_hash, user_agent_short, status, published, files_published, comment, updated_at,
files: [{case_id, name, kind, bytes}]}`. The POST takes any subset of `status`, `published`,
`files_published` (booleans), `own_url`, `comment`.

Public feed: `GET /api/cases/public` — accepted and published only, newest event first, up to 500:
`{count, items: [{id, category, summary, filed, result, date, source_url, own_url,
files: [{url, kind}]}], labels: {category: {ru, en, sr}}}`. The site page `/kejsy/` (ru/en/sr)
reads it in the browser and shows «Подтверждено источником» when `source_url` is set, otherwise
«Личный опыт».

Backup: `feedback.db` is in the nightly bot backup; the files are not, so `alta-aod-check.service`
runs `python -m alta_feedback.uploads` after the AOD check and writes
`/var/backups/bots/alta-cases/<date>.tar.gz` when the folder changed (adding or deleting a file
changes it), refreshing the previous tar otherwise. A deleted file stays in older tars until they
are rotated.

## Questions to AOD (`/voprosy-aod/`)

Depositors send questions to AOD (Agencija za osiguranje depozita) at
`https://alta.smolevich.com/voprosy-aod/` (also `/en/voprosy-aod/`, `/sr/voprosy-aod/`; linked from the
«Вопросы и ответы» page). Fields: a topic (`payout`, `over_limit`, `accounts`, `documents`, `nonresidents`,
`other`), the question (up to 1500 characters, through `scrub_pii`) and an optional e-mail for the answer.
Protection as on the proposal form: honeypot, the proof-of-work checkbox, 5 an hour per IP hash. Nothing
is public; the page is `noindex`.

Nothing is sent to AOD automatically: a person writes and sends the letter. Weekly cycle: remove
duplicates (`duplicate`), mark what AOD has already answered (`answered`, needs `answer_url`), put the
rest into the letter and mark each `sent` with its number in the letter (`letter_item`) and the letter date
(`letter_date`, `YYYY-MM-DD`); junk is `spam` («мусор»). Statuses: `new`, `in_review`, `duplicate`,
`answered`, `sent`, `rejected`, `test`, `spam`; plus a private comment.

Export for the working group: the «Выгрузить CSV для РГ» button on the admin page, or
`GET /admin/proposals/aod/export` (CSV with a BOM; `?format=json` for JSON). Every question with topic,
text, status and the mark in words («вошёл в вопрос № 3 письма от 09.12.2026», «уже был ответ: <link>»,
«мусор»); no e-mail, IP hash or browser.

Admin page: `/predlozheniya/admin/?type=aod` (or «Тип» → «Вопросы в AOD»), same Access sign-in. From the
terminal (token as above, the API is behind Access):

```bash
printf 'Authorization: Bearer %s\n' "$ADMIN_TOKEN" | ssh -o ClearAllForwardings=yes bot-server \
  'curl -fsS -H @- "http://127.0.0.1:8102/admin/proposals/aod?status=new"' | jq
printf 'Authorization: Bearer %s\n' "$ADMIN_TOKEN" | ssh -o ClearAllForwardings=yes bot-server \
  'curl -fsS -H @- -H "Content-Type: application/json" -d "{\"status\":\"sent\",\"letter_item\":\"3\",\"letter_date\":\"2026-12-09\"}" \
     http://127.0.0.1:8102/admin/proposals/aod/12'
# remove for good (test entries)
printf 'Authorization: Bearer %s\n' "$ADMIN_TOKEN" | ssh -o ClearAllForwardings=yes bot-server \
  'curl -fsS -H @- -X DELETE http://127.0.0.1:8102/admin/proposals/aod/12'
```

An item: `{id, created_at, topic, question, email, lang, ip_hash, user_agent_short, status, comment,
updated_at, letter_item, letter_date, answer_url}`. The POST takes any subset of `status`, `comment`,
`letter_item`, `letter_date`, `answer_url`; `sent` and `answered` are refused without their fields.

## Public JSON

`GET /api/accounts/public` — no token, `accepted` only, most recent visits first, up to
2000. Optional `limit` (1–2000) and `cursor` page through the rest: with either of them the
response also has `next_cursor` (`<visit_date>_<id>` of the last item, `null` on the last page),
passed back as `cursor`. A broken cursor starts from the top. Without them the response is:

```json
{"count": 1,
 "items": [{"id": 7, "visit_date": "2026-10-31", "bank": "OTP banka", "city": "Нови-Сад",
            "account_type": "entrepreneur", "result": "refused", "residency": "boravak",
            "documents": ["passport", "apr", "Справка из налоговой"], "comment": "…"}],
 "labels": {"account_type": {…}, "result": {…}, "residency": {…}, "documents": {…}}}
```

`branch` is shown only if at least two accepted reports name that branch of that bank (counted
over all accepted reports, not the page), otherwise it is `null` (the same rule as the stats page). `bank` and `city` are display names; `account_type`, `result`, `residency`, `documents`
are codes with captions in `labels`. `residency` and `documents` may also hold the
person's own text if they entered a value outside the list.

## Poštanska free slots (`/slots/`)

`/api/postanska-slots` mirrors the open JSON of the bank's booking form
(`info.posted.co.rs/osiguranje/inc/osiguranje_termini.php`, no personal data, no captcha) for readers
whose country cannot open the form. Display only: nothing is booked or sent. Apart from the admin: the
only cookie is `alta_slots`, nothing in `/pochta` or `mail_*` is involved.

Two steps, both `POST`:

- `/branches` takes the proof-of-work from `/account/challenge` (no Turnstile/reCAPTCHA, they do not load
  from Russia) as `{"altcha": "<token>"}`. No valid token or a replayed one is 403. It answers the directory
  `{status: ok|stale|none, stale, fetched_at, branches: [{id, tip, name, city, name_lat, city_lat}]}`
  (head office first), kept in memory for 6 hours, and sets the slots session: cookie `alta_slots`,
  `<expiry>.<HMAC>` signed with a key derived from `IP_SALT`, 15 minutes, httpOnly, SameSite=Strict,
  path `/api/postanska-slots`. While the session is valid `/branches` needs no token.
- `/branch/<tip>/<id>` (`tip` is `specijalizovana` or `isplatna`) needs only the session (none, forged or
  expired is 403), takes no token, and answers `{status, stale, fetched_at, branch: {..., days: [{date,
  closed, slots}]}}` for that branch. A branch not in the directory is 404 without asking the bank. Micro-cache
  of 60 s per branch; after a bank failure the bank is not asked again for a minute. More than 60 branch
  requests an hour per IP hash is 429 (in memory only).

`stale` is the last good copy kept in memory after an error, `none` means no copy and the bank not
answering.

## Branch directory

`src/alta_feedback/data/branches.json` — branches of every bank in the form, taken only from
the banks' own sites (branch-locator JSON, page or PDF; never Google Maps). Each bank has
`source`, `collected_at`, `status` and `branches: [{city, name, address}]`. Rebuild:

```bash
uv run scripts/build_branches.py            # all banks
uv run scripts/build_branches.py otp erste  # only these
```

If a bank's site fails, the bank keeps its previous list and date; a bank with no list gets
`status: "unavailable"` and the form offers only free text for it. The form asks
`/account/branches?bank=…&city=…` for hints of that bank in that city. The file lives in the
package, not in `data/`: `data/` is the database directory and the deploy copies only `src/`.

## AOD PDF archive

The write-up shows PDFs from www.aod.rs (quarterly bankruptcy reports, the AOD monograph, legal
framework) from our own copy, so they stay readable if AOD takes them down. The list is
`src/alta_feedback/data/aod_archive.json` (`name`, original `url`, `public`, `sha256`, `bytes`,
`fetched`); the site build (`src/data/pdfs.ts` at the repository root) reads the same file.

- On the server: `/opt/alta-feedback/data/aod/` — `public/` is served at `/docs/aod/<name>` (ETag,
  Range, one day of cache); `private/` holds documents with lists of private creditors (AOD's
  distribution notices, the 2014 Official Gazette page) and is never served — the site links to AOD
  for those; `versions/<name>-<date>.pdf` keeps an original that changed after our copy.
- `alta-aod-check.timer` (03:20 UTC) runs `python -m alta_feedback.aod_archive`: downloads missing
  copies, compares every original with what we have, saves a changed one beside it, appends a line to
  `data/aod/check.log` and prints a summary to the journal
  (`journalctl -u alta-aod-check --since today`). An unavailable original is not a failure: the site
  keeps serving our copy. There is no alert yet — the log is the report.
- While a public copy is missing (before the first run), `/docs/aod/<name>` redirects to the original.
- Backup: each run writes `/var/backups/bots/alta-aod/<date>.tar.gz` when the archive changed and
  refreshes the previous one otherwise; the nightly `hetzner-offsite-backup` copies it to R2
  (encrypted), and the weekly backup check verifies it.
- The site keeps showing the copy from the manifest. To switch to a newer version, replace the file
  in the manifest (new `sha256`/`bytes`/`fetched`).

## «Почта» (`/pochta/`)

Internal section for the working group: sign-in through Telegram, roles, later the contact@ mailbox.
Not behind Cloudflare Access — the service checks everything itself (`mail_auth.py`, `mail_web.py`).

- **Sign-in.** The Telegram Login Widget of the bot in `MAIL_BOT_USERNAME` sends the person to
  `/pochta/login`; the service checks the widget hash (HMAC-SHA256 with `sha256(bot token)`), its age
  (5 minutes) and that the same hash was not used before, then asks the bot `getChatMember` in
  `MAIL_WG_CHAT_ID`. Only admins of the group (`creator`, `administrator`) get in; plain members are refused with
  «Вход открыт только администраторам…». Only «user not found» / «not a member» from `getChatMember`
  is a definite no: any other error (08.12.2026 it answered `PARTICIPANT_ID_INVALID` for real admins) is
  checked against `getChatAdministrators` (cached 60 s); if that fails too, the person sees «Telegram
  сейчас не отвечает», not a refusal. Every refused sign-in with a valid signature goes to the journal
  as «вход не удался» with the reason and Telegram's answer; forged widget data is not written. A newly admitted admin starts as «читатель». The owner (`MAIL_OWNER_TG_ID`) and the exceptions in `MAIL_EXTRA_TG_IDS` (Telegram ids, comma-separated:
  people who work on mailings but are not group admins) are let in without the group check; an
  exception starts as «читатель» too. Removing an id from the list puts the person back on the group check.
- **Session.** Signed cookie `alta_mail` with a random session id that is also in `mail_sessions`;
  «Выйти» revokes it on the server. 12 hours. Admin status is re-checked every 10 minutes; a definite
  "not an admin" (left, removed or demoted) switches the person off and ends all their sessions; if
  Telegram does not answer, an admin confirmed within the last 2 hours stays in.
- **CSRF.** Every POST needs our Origin (or Referer) and the session's token in the form.
- **Roles.** New people come in as «читатель»; the owner changes roles on `/pochta/users`
  («может отвечать», «может рассылать»). Nobody becomes owner from the page.
  A role for someone who has not signed in yet (no row on `/pochta/users`) is set on the server:
  `sudo -u alta env DATA_DIR=/opt/alta-feedback/data /opt/alta-bankruptcy/.venv/bin/python -m
  alta_feedback.mail_admin grant <tg_id> sender|replier|reader` (written to the journal as a role
  change from the server). It does not let anyone in: the group admin check or `MAIL_EXTRA_TG_IDS`
  still decides, and the owner's role cannot be changed this way. `/pochta/journal` is
  the audit log.
- **Settings** (`.env`, written by the deploy): `MAIL_BOT_TOKEN` and `MAIL_BOT_USERNAME` from Vault
  (env secret `VAULT_MAIL_BOT_PATH`, fields `token`, `username`), `MAIL_WG_CHAT_ID`, `MAIL_OWNER_TG_ID` and
  `MAIL_EXTRA_TG_IDS` (optional) from `production` environment secrets (a variable would be printed in the public job log). Any of them empty — the section shows «Вход пока не включён».
- **Writing** (`mail_compose.py` pure rules, `mail_outbox.py` routes, `mail_send.py` Resend and the
  owner notice). «Написать» (role «может рассылать» and up) → «Предпросмотр» saves a draft and
  shows every letter as its recipient will get it (sandboxed frame, «Компьютер» / «Телефон»);
  «Отправить» exists only there. One letter per recipient, from `contact@alta.smolevich.com`
  (`MAIL_FROM`), Reply-To the same address, footer links from the letter template. «Язык письма» (sr/ru/en)
  sets the header, the greeting and the signature, so a Serbian letter has no Russian line. The greeting
  is skipped when the text opens with its own salutation («Poštovani…», «Уважаемые…», «Dear…») or the
  author ticks «Без приветствия» (`mail_drafts.no_greeting`).
  Variables: `{{name}}` (the name from «Имя <адрес>», otherwise the default for the letter's language;
  the template's «Обращение, если имени нет»), `{{email}}`;
  an unknown variable is an error. «Предпросмотр теста себе» goes only to the address the person
  saved on the section's main page and is open to «может отвечать» too.
- **Attachments** (`mail_files.py`): up to 5 files, PDF, DOCX, JPG or PNG by content (not by name),
  10 MB together per letter; every recipient gets them in their own letter (Resend takes 40 MB after
  Base64). They are saved with the draft in `$DATA_DIR/mail-out-files/` (table `mail_draft_files`,
  a 2 GB quota of its own, nothing is deleted automatically yet), a test to self carries the same
  files, and a changed file needs a new test. Photos are saved again without EXIF; a file missing
  from disk at send time fails the letter. `mail_sent.attachments` keeps the file names of every letter that went out;
  `/pochta/sent` and the draft page show them.
- **Signature** (defaults in `mail_compose.SIGNATURE_TEXTS`, editable in the letter template): the same two lines as the group's letters to AOD
  («Група поверилаца ALTA BANKE A.D. BEOGRAD – U STEČAJU» and what the group is), in the language picked
  on the compose form: SR (default), RU or EN. The language also sets «С уважением», the sender name and
  the footer link labels; the reply address and links stay. The form shows the full signature under
  the switch, and the draft page repeats it. The choice is stored in
  `mail_drafts.signature_lang` and `mail_sent.signature_lang` (NULL = a letter from before, Russian),
  a test to self is signed the same way, and a test in another language does not clear a mailing.
- **Letter template** (`/pochta/template`, `mail_template.py`, table `mail_template_versions`): per
  language the header, both greetings (`{name}` is the only placeholder), the default form of address,
  «С уважением», the group name (also the sender name), the line about the group, and the three footer
  links with their labels. The owner edits one language at a time; every save that changes something
  is a new version, and letters, previews and tests use the newest one from the next render on. The
  page lists every version (when, who, field by field old → new, full texts); «Вернуть эту версию»
  adds a copy of an old version as the newest, so the history never changes. «Может рассылать» sees
  the page read-only. Version 1 is written on the first start from `mail_compose.SIGNATURE_TEXTS`
  plus the link and «Обращение» values the old settings form had saved, so the deploy changes no
  letter. Edits and rollbacks are in the journal («изменил шаблон письма», «вернул версию шаблона»).
- **Limits** (`/pochta/settings`, owner; the defaults hold until the owner saves the form): per
  person 80 an hour and 80 a day, so a mailing to the 57-address press list fits; one letter a day to
  the same address (replies in a thread the person started are exempt — used by the inbox); the same
  subject and text never twice to the same address; any letter that is not a reply to
  incoming mail or a test to self, to any number of recipients — «может рассылать» and the owner,
  checked again on every send (a role taken away after the draft was prepared blocks it); the whole service 90 a day (Resend free plan: 100). Over the global cap the
  send stops and the owner gets one Telegram message a day from the login bot (the owner must have
  pressed Start in it once). Only successful sends count. A second click on «Отправить» does
  nothing (the draft is claimed once), and Resend gets an `Idempotency-Key` per draft and recipient;
  a 429 from Resend (rate limit per team) is retried once after its `retry-after`.
- **Mass mail** (more than one address, whoever it goes to; a test to self is not mass mail, a
  reply goes to one address only).
  «Отправить» on the preview is replaced by «Отправить тест себе»: the same letter goes only to the
  author's own test address, set in «Настройки» by everyone who may reply. A new test address works only after its owner opens the link
  in a fixed-text letter sent to it (`/pochta/me/test-email/confirm/<token>`, signed in as the same
  admin); until then tests go to the previous confirmed address. The send stays locked until that test went out within the last
  24 hours for the same version of the letter — subject, text, letter template, variable list and
  the signature language, the template texts of that language (`mail_compose.draft_version`) and the author pressed «Письмо пришло,
  всё в порядке» on the preview after the latest such test (`mail_test_ok`, journal «проверил тест»);
  any change needs a new test and a new confirmation, and so does a repeated test. The check is on
  the server for both the confirmation screen and the send (`mail_compose.self_test_passed`). Then a
  confirmation page shows the number of recipients, three of the letters as they will be sent
  (first, middle, last), what is left of the author's and the service's daily limits, and the send
  goes only after the author types that number. The owner can tick «пробный прогон» there: nothing
  is sent, the run is written to the journal and the notice goes only to the owner.
- **Notices** (`mail_notice.py`, sent by the login bot). After every mass send the owner and every
  active «может рассылать» get «📨 Рассылка «тема» — N адресов (ушло X, ошибок Y), запустил(а) …,
  time in Belgrade, link to the journal entry» (`/pochta/journal/<id>`, open to «может рассылать»).
  From 50 recipients a notice also goes at the start. Single letters and replies are only in the
  journal. The bot can write only to people who pressed Start in it; a 403 is remembered and the
  section's main page asks that person to press Start.
- **Audit:** `/pochta/sent` (every letter, recipient, result) and `/pochta/journal` (who sent
  what, test sends, settings and template changes, cap hits).
- **Resend key:** send-only key from Vault (env secret `VAULT_MAIL_RESEND_PATH`, field `api_key`) to
  `RESEND_API_KEY` in `.env`; empty — sending answers «отправка не настроена».
- **Inbox** (`mail_inbound.py` pure parsing and signature, `mail_inbox_web.py` routes). Cloudflare
  Email Routing sends `contact@alta.smolevich.com` to the Email Worker `alta-mail-inbound`
  (`backend/mail-worker/`, deployed by `deploy-mail-worker.yml`). The Worker first forwards the
  letter to the owner's Gmail (`FORWARD_TO`, an already verified destination), then POSTs the raw
  letter to `/api/mail/inbound` with `X-Alta-Timestamp` and `X-Alta-Signature` (HMAC-SHA256 of
  `"<timestamp>." + raw` with `MAIL_INBOUND_SECRET`, 5 minutes), up to 3 attempts. If the site is
  down, the letter is still in Gmail. Duplicates (same Message-ID) are stored once.
- **Reading:** every signed-in admin, «читатель» included, sees the inbox on `/pochta/`. The letter's HTML is
  shown only in a sandboxed frame under a CSP without remote images (no read receipts through
  tracking pixels); attachments are always downloaded (`application/octet-stream`, `attachment`),
  never rendered on our origin. Files live in `$DATA_DIR/mail-files/` — not in the nightly database
  backup; Gmail keeps the original. Above 2 GB of stored files (`mail_store.FILES_QUOTA`) or short of
  free disk, a letter is stored without its files.
- **Replying** («может отвечать» and up): «Ответить» goes only to the letter's sender (Reply-To if
  set), with `In-Reply-To`/`References`, so it lands in the person's own thread; such replies are
  exempt from the one-letter-a-day rule for that person. The letter becomes «отвечено».
- **Switching it on** (one time): Vault (path in the env secret `VAULT_MAIL_INBOUND_PATH`, field
  `secret`) and the same value
  as the `production` environment secret `MAIL_INBOUND_SECRET`; `MAIL_FORWARD_TO` (env secret, the
  Gmail address); env secret `VAULT_MAIL_INBOUND_PATH`, variable `CF_ACCOUNT_ID`; env secret
  `CF_MAIL_WORKER_TOKEN` — a Cloudflare API token with *Account → Workers Scripts: Edit*. After the
  Worker is deployed, in Email Routing → Routing rules the rule `contact@alta.smolevich.com` gets
  the action «Send to a Worker» → `alta-mail-inbound` (instead of «Send to an email»). Rolling back
  is the reverse: set the action back to the Gmail address.
- **Bot requirements.** The bot must be a member of the working group (no admin rights needed) and
  its domain must be `alta.smolevich.com` in @BotFather (`/setdomain`), otherwise the widget says
  "Bot domain invalid".

## Deploy

`.github/workflows/deploy-backend.yml` at the repository root, on push to `main` that touches
`backend/` (and manually): tests and lint → copy to the server over Tailscale → `uv sync` → restart
`alta-bankruptcy.service` (`127.0.0.1:8102`) → check `/healthz` and the pages. The deploy reads
`ADMIN_TOKEN` and `IP_SALT` from Vault (AppRole; paths in the `production` environment secrets `VAULT_*`) and
writes them to `.env` next to the app; if the read fails, the previous values are kept. The Access
settings have defaults in the code (`cf_access.DEFAULTS`).
The service runs as the system user `alta` (created by the deploy) with `ProtectHome=yes`,
`ProtectSystem=strict` and no capabilities; it writes only the data dir (owned by `alta`), the code and
the uv interpreter (`/opt/alta-bankruptcy/python`) are root-owned and group-readable. Before the restart the deploy
checks that `alta` can import the app and write the database; if the new unit does not answer
`/healthz` as `alta`, the previous unit files are put back and the service restarted on them, and the job fails. `alta-aod-check.service` stays root, because it
writes the backup dirs under `/var/backups/bots`.
Rollback and the old `alta-feedback.service` fallback are in `docs/deploy.md` at the repository root.
What the forms store and for how long: `docs/privacy.md`.

- **Do not change the salt without a reason:** every IP hash changes with it and the rate
  limit resets.
