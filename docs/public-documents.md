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
