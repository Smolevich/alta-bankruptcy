# Data the site collects

Principle: the site does not collect personal data. It needs no account, sets no cookies of its own
and shows no ads. What it cannot avoid for spam protection is listed below. Every statement here
follows the code; when the code changes, this file changes in the same PR.

Code: `backend/src/alta_feedback/` (`store.py` holds the schema, `main.py` the handlers).

## Forms

All forms are served by the backend and write to one SQLite database, `feedback.db`.

| Form | Where | Stored | Public |
|---|---|---|---|
| Correction | `/?s=…` (button «Предложить правку») | section, text, source, optional `contact` | nothing; read by moderators |
| Account report | `/account` | bank, city, branch, account type, result, visit date, residency, documents, comment | accepted reports on `/account/stats` and `/api/accounts/public`; a branch only from two reports up |
| Material proposal | `/predlozheniya/` | title, text, document link, sources, target, optional `contact` | everything except `contact`, on the unindexed `/predlozheniya/` page |
| Case | `/predlozheniya/?type=case` | category, summary, what was filed, result, date, sources, own link, optional `contact`, up to 10 files (JPG/PNG/HEIC/PDF) | accepted and published cases in `/api/cases/public`; files only when the moderator also publishes them |
| Question to AOD | `/voprosy-aod/` | topic, question, form language, optional `email` for the answer | nothing; moderators send questions to AOD in a weekly batch without the e-mail |
| Free slots view | `/slots/` (`POST /api/postanska-slots/*`) | nothing about the person: the used proof-of-work challenge only, and a signed 15-minute session cookie that carries only its expiry; the hourly limit counts IP hashes in memory | the bank's free appointment times, shown with the time of receipt |
| Queue mark | Poštanska branch map (`/api/queue`) | branch, one of four states, comment, «near the branch» yes/no | aggregated counts per branch |

Free-text fields of account reports, queue marks, cases and questions to AOD pass through `scrub_pii`
(`accounts.py`): anything that looks like an email, phone, JMBG, account or passport number is
replaced with «[скрыто]» before it is saved. Correction and proposal texts are stored as typed.

`contact` is an optional free-text field («name or handle for contact»). It is never published and
is shown only to moderators. The same goes for the optional `email` of a question to AOD: it is only
for telling the person that an answer arrived and is not passed to AOD.

Case files: images are decoded and re-encoded (EXIF and trailing data dropped, HEIC → JPEG); PDFs are
kept as they are. Files live in `$DATA_DIR/case-files/` and are served publicly only after the
moderator sets both `published` and `files_published`.

Queue marks: if the person allows geolocation, the browser sends coordinates; the server only
computes whether they are within 500 m of the branch (`queues.near_branch`) and stores that yes/no,
never the coordinates.

## Technical traces

Every submission also stores:

- `ip_hash`: the first 32 hex characters of `sha256("<IP_SALT>:<IP>")`. The IP comes from
  Cloudflare's `CF-Connecting-IP`. `IP_SALT` is a secret from Vault; the IP itself is not stored.
  Purpose: rate limit (5 submissions an hour per form, 60 queue marks and 30 case files an hour) and counting people
  rather than submissions in the stats.
- `user_agent_short`: the first 120 characters of the `User-Agent` header. Purpose: sorting out a
  spam wave.
- queue marks only, `voter`: a salted hash of a random `device_id` the page keeps in the browser's
  `localStorage` (or the IP hash without one), so one person counts once.

Retention: `ip_hash`, `user_agent_short` and `voter` are wiped from rows older than 30 days
(`TRACE_TTL`, `Store.forget_old_traces`). The wipe runs on the next submission of any form, not on a
timer.

Logs: uvicorn runs with `--no-access-log`, so the service writes no request lines with IPs.

Proof-of-work check («I'm not a robot»): the challenge is embedded in the page and signed by the
server; no cookies or third-party requests. Used challenges are kept until they expire, to stop
reuse.

## Analytics

Every page loads Cloudflare Web Analytics (`static.cloudflareinsights.com/beacon.min.js`, token in
`astro.config.mjs` and `templates/base.html`). It sets no cookies and reports page views and
performance to Cloudflare. There is no Google Analytics.

The reference pages (the Astro build; not the backend forms, the admin pages or `/pochta/`) also
run an own visit counter, the one the LaVioLab sites use for the analytics.smolevich.com dashboard
(`src/scripts/site-counter.ts`, loaded from `src/components/Footer.astro`). Once per tab it posts to
the same-origin `/api/arrival`, a Cloudflare Worker in Stas's account with its own D1 database:

- the referrer, the landing page's `utm_source` and `utm_medium`, the landing path and the page
  language; Cloudflare adds the country, the Worker the browser family and device type from the
  User-Agent (the raw header is not stored);
- clicks on links and buttons and opened questions or expandable blocks (`src/lib/site-clicks.mjs`
  and `src/lib/all-clicks.ts`): the page or section a link leads to, the domain of another site, or
  the fixed name of a button (`src/lib/click-names.mjs`). Nothing typed and no answer is sent: for
  a queue report only the press of a button is recorded, without the branch or the state chosen. Each click carries
  where the visit in that tab began.

No IP, no cookie and no identifier: two rows cannot be tied to one person. The browser keeps, in
`sessionStorage` until the tab is closed, a note that the visit was counted and where it began. A
browser opened once with `?team=1` is marked as ours in `localStorage` and counted apart.

Cloudflare proxies all traffic and therefore sees visitors' IP addresses under its own terms; the
site does not receive those logs.

## Browser-only features

The payout calculator, the document editor and the checklists keep their data in the browser
(`localStorage`) and send nothing. Voice input uses the browser's Web Speech API: the audio goes to
the browser vendor's recogniser (Google for Chrome, Apple for Safari), which the form states under
the button.

## «Почта» section (`/pochta/`)

An internal section for administrators of the depositors' working group, not for site visitors. Sign-in is
the Telegram Login Widget; the section sets one session cookie, `alta_mail` (HttpOnly, Secure,
SameSite=Lax, path `/pochta`, 12 hours). Admin status in the working group is checked with the bot's
`getChatMember` at sign-in and again every 10 minutes (when it errors, `getChatAdministrators`).

Stored in `feedback.db` (`mail_store.py`): for each person who signed in — Telegram id, display name,
username, role, time of the last sign-in and of the last membership check, the optional address for
test letters; open sessions (random id, expiry); drafts and sent letters (recipients' addresses and
names as typed, subject, text, result) for the audit and the per-recipient limits;
incoming letters to contact@alta.smolevich.com (sender, subject, text, HTML) and their attachments
(files in `$DATA_DIR/mail-files/`), with a copy in the owner's Gmail; the audit log (who signed in, changed a role or, later, sent an email, and when; a refused sign-in
with a valid Telegram signature keeps only the Telegram id, the reason and Telegram's error text, no name). This is
the one place where the site keeps a person's identity, because sending email in the group's name
needs to know who did it. Nothing from it is public; only the owner sees the member list and the log.

## Who has access

- Moderators: the admin API with `ADMIN_TOKEN` (corrections, account reports, queue marks) and the
  admin pages behind Cloudflare Access for addresses in `ADMIN_EMAILS` (proposals, cases, questions to AOD). They see
  `contact`, `ip_hash` and `user_agent_short`.
- Server administrators: the database on the server and its backups. `feedback.db` is in the nightly
  bot backup to R2; case files and the AOD archive have their own tar backups
  (`/var/backups/bots/alta-cases`, `/var/backups/bots/alta-aod`). Backups keep the rows as they were
  on the backup date, including traces not yet wiped; their rotation is set in the `infra` repo.

## Serbian law and GDPR

The site falls under the Serbian Law on Personal Data Protection (Zakon o zaštiti podataka o
ličnosti, modelled on GDPR) and, for visitors from the EU, GDPR. In plain terms:

- Most forms ask for no personal data; the optional `contact` and case files are given voluntarily,
  for the stated purpose.
- The IP hash is pseudonymous data, not anonymous: with the salt it can be matched to a known IP.
  It is kept only for spam protection and counting people, and wiped after 30 days.
- A person can ask for their submission to be deleted; moderators can delete proposals, cases and questions to AOD
  through the admin API, and set any entry to `spam` or `rejected`.

This file describes what the code does. It is not a legal opinion, and the site makes no promises
beyond it.
