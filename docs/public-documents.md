# Public and private documents

The repository is public, and so is its history: anything pushed can be fetched by commit SHA long
after it is deleted. So the rule is simple.

**Git holds only a file that may be given to anyone without a login, metadata included.** Everything
else lives in private storage and never enters the repository, not even in a branch.

## Three classes

Every file in `public/docs` has a class in the registry `docs/public-docs.json`.

| Class | What | Rule |
|---|---|---|
| `official` | A document with a public address of an agency, court or bank (`source_url`) | Copied byte for byte: the CSP lets the embedded viewer open only our domain. If its metadata names a person, the copy is cleaned and the registry keeps the original's hash. A signed PDF is never cleaned: if it cannot be published as is, the site links to the original only. |
| `own` | Made by us: letters, conversions of Word forms, printouts of web pages, samples | Neutral metadata set by us. |
| `received` | Came from a non-public source: an email, a form or an example from a depositor (`origin`) | Published only with a review mark bound to the file's sha256: if the file changes, the mark no longer counts. |

The depositor files on `/account/stats` and the claim-sample pages are `received`: their personal data
was redacted before publication and they stay on the site (maintainer decision of 2026-12-10).

## Registry fields

One entry per file in `public/docs`, no personal data in the registry itself.

| Field | Meaning |
|---|---|
| `file` | Path inside `public/docs` |
| `class` | `official`, `own` or `received` |
| `sha256`, `bytes` | The published copy |
| `source_url` | The original; required for `official`, `null` when there is none |
| `origin` | Where a `received` file came from (`depositor`, an email) |
| `source_sha256` | Hash of the original when our copy differs from it |
| `changes` | `none`, `metadata-cleaned`, `converted-from-word` or `printed-from-web` |
| `signed` | The PDF carries a digital signature |
| `review` | `{date, by, sha256, note}`; required for `received`, `sha256` equals the file's |

Adding a document: put the file in `public/docs`, add its entry with the current hash
(`shasum -a 256 <file>`), and for `received` a review mark after reading the whole file, scans
included. The lists that drive the pages (`src/data/pdfs.ts`, `documents.ts`, `aod-forms.ts`,
`backend/src/alta_feedback/data/bank_forms.json`) still name files separately; they are to be
derived from the registry later.

## Checks (docs-guard)

`scripts/check-docs.mjs` runs in two places: the opt-in pre-push hook and the CI job `docs-guard` on
every PR and push to main. The `build` job also checks that the built site serves no document outside
the registry.

The hook is installed with `npm ci && scripts/install-hooks.sh`, which copies `.githooks/pre-push` and
the checker into `.git/docs-guard/`: it keeps running when an old branch without these files is checked
out. Re-run the script after either file changes (the copy does not update itself). `core.hooksPath`
replaces `.git/hooks`, so hooks kept there stop running. It checks every document blob in every commit being
pushed, merge commits included, each against the registry of its own commit, and compares a new branch
with the remote's live heads rather than possibly stale `origin/*` refs, so an old local branch with
pre-cleaning files is caught. It blocks when:

1. a file is in `public/docs` without a registry entry, or an entry has no file; a PDF, DOCX or DOC
   anywhere else in the repository or the built site;
2. sha256 or size differs from the registry;
3. the type is not PDF, DOCX or DOC, the content does not match the extension, or the file is over 20 MB;
4. author-type metadata (PDF Author and XMP `dc:creator`, DOCX creator, last modified by, company,
   manager) names anyone but an institution or a machine default from the allowlist in the script,
   or any metadata holds an email address; for a PDF this covers every earlier revision kept in the
   file by incremental saves (rule 5 too);
5. a PDF is encrypted, or has embedded files, JavaScript, annotations other than links and form
   widgets, filled form fields, or a signature that the registry's `signed` flag does not declare;
6. a DOCX has comments or a people list, tracked changes (formatting changes too), hidden text,
   embedded objects or embedded documents; a DOC passes only as an
   `official` copy (as published or metadata-cleaned), since its metadata cannot be inspected reliably;
7. a `received` file has no review mark for its current sha256.

Findings name the file and the rule, never the value found: CI logs are public.

**Known exceptions** wait for a decision in `scripts/docs-guard-exceptions.json`: file, sha256, rule
and a TODO note. CI prints them as warnings. Each is bound to the file's hash, so once the file is
cleaned or replaced the entry goes stale and fails the check until it is removed.

Never push with `--no-verify`. To publish a new document, add its registry entry in the same commit.

## What a human checks

No automatic check can say a file is clean. Before a `received` file or a new kind of document is
published, read it for: email addresses outside official domains, phone numbers, 13-digit numbers
(JMBG), account numbers, scans without a text layer, text under black boxes and invisible text.

## Private storage

What may not be published goes to a private Cloudflare R2 bucket, `alta-private`, on the maintainer's
account: no public access, no custom domain, no key on the site server, in CI or in this repository.
It holds originals before metadata cleaning, letters and attachments received about ALTA, and copies
of the repository's history from before it was rewritten. Its index lives outside the repository.

Working data of the backend stays where it is: AOD documents with creditor lists
(`aod/private/`), case files and mail attachments on the server, backed up encrypted to R2 every night
(see `docs/privacy.md` and `backend/docs/ops.md`).
