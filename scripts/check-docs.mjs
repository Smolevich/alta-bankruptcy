// docs-guard: every file served from public/docs is in the registry docs/public-docs.json, matches its hash,
// and carries no personal data in places a human reviewer does not see (metadata, comments, attachments).
// The repository is public, so a file is exposed the moment it is pushed: the same checks run in the opt-in
// pre-push hook (.githooks/pre-push, --push mode) and in CI.
//
//   node scripts/check-docs.mjs                 check public/docs against the registry (CI, docs-guard job)
//   node scripts/check-docs.mjs --report        same, prints every finding but exits 0 (measurement)
//   node scripts/check-docs.mjs --dist dist     the built site serves only registered documents
//   node scripts/check-docs.mjs --push <remote> pre-push hook: every document blob in the commits being pushed
//   node scripts/check-docs.mjs --hash <file>   sha256 and size for a new registry entry
//
// Findings name the file and the rule, never the value found: CI logs are public too.
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { inflateRawSync } from 'node:zlib';
import {
	PDFArray,
	PDFDict,
	PDFDocument,
	PDFHexString,
	PDFName,
	PDFRawStream,
	PDFRef,
	PDFString,
	decodePDFRawStream,
} from 'pdf-lib';

export const DOCS_DIR = 'public/docs';
export const REGISTRY_PATH = 'docs/public-docs.json';
export const EXCEPTIONS_PATH = 'scripts/docs-guard-exceptions.json';
export const MAX_BYTES = 20 * 1024 * 1024;
export const CLASSES = ['official', 'own', 'received'];
const EXTENSIONS = ['pdf', 'docx', 'doc'];

// Author-type metadata may name an institution or a program, never a person. Kept here, not in the registry,
// so widening it goes through code-owner review.
export const ALLOWED_AUTHORS = new Set(
	[
		'AOD',
		'Agencija za osiguranje depozita',
		'Агенција за осигурање депозита',
		'Narodna banka Srbije',
		'NBS',
		'ALTA banka',
		'Alta banka a.d. Beograd',
		'Poštanska štedionica',
		'Banka Poštanska štedionica a.d. Beograd',
		'ProCredit Bank',
		'UniCredit Bank',
		'Adriatic Bank',
		'Microsoft Office User',
		'alta.smolevich.com',
		'Сектор за правне и опште послове',
	].map((s) => s.toLowerCase()),
);

// Default machine and tool names, not people: "PC", "PC 00027", library defaults.
const MACHINE_AUTHORS = [/^PC( \d+)?$/i, /^python-docx$/i];

const EMAIL = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/;

// Annotations that are page content: every other type (markup, notes, shapes, redactions) carries an author
// in /T or a note, so it is treated as a comment.
const CONTENT_ANNOTS = new Set(['Link', 'Widget'].map((n) => PDFName.of(n)));
const AUTHOR_KEYS = ['/Author', '/Company', '/Manager', '/LastModifiedBy'];

/** Each rule a finding can carry; the text is what CI prints. */
export const RULES = {
	'not-registered': 'file is in public/docs but has no registry entry',
	'missing-file': 'registry entry has no file in public/docs',
	'hash-mismatch': 'sha256 or size differs from the registry',
	'bad-entry': 'registry entry is incomplete or invalid',
	'type': 'only PDF, DOCX and DOC are allowed, and the content must match the extension',
	'too-large': `file is over ${MAX_BYTES} bytes`,
	'meta-author': 'author/creator/company/last-modified-by metadata names someone outside the allowlist',
	'meta-email': 'metadata contains an email address',
	'embedded-file': 'document has embedded or attached files',
	'javascript': 'PDF contains JavaScript',
	'comment': 'document has comments or annotation notes',
	'form-filled': 'PDF form fields hold values',
	'encrypted': 'PDF is encrypted, so its contents cannot be checked',
	'outside-docs': 'a document outside public/docs is not served through the registry',
	'signature-unexpected': 'PDF signature state differs from the registry `signed` flag',
	'tracked-changes': 'DOCX has tracked insertions or deletions',
	'hidden-text': 'DOCX has hidden text',
	'doc-not-official': 'legacy DOC cannot be inspected: allowed only as an official copy, as published or metadata-cleaned',
	'unparsable': 'file could not be parsed',
	'review-missing': 'class `received` needs a review mark bound to the current sha256',
	'stale-exception': 'known exception no longer matches the file (fixed or changed): remove it',
};

export const sha256 = (bytes) => createHash('sha256').update(bytes).digest('hex');

const ext = (name) => name.split('.').pop().toLowerCase();

const decodeText = (obj) => (obj instanceof PDFString || obj instanceof PDFHexString ? obj.decodeText() : undefined);

/** Values of an XML property in element form (every <rdf:li> under <dc:creator>) and attribute form (pdf:Author="…"). */
function xmlValues(xml, tag) {
	const out = [];
	const re = new RegExp(`<${tag}(?:\\s[^>]*)?>([\\s\\S]*?)</${tag}>`, 'g');
	for (const m of xml.matchAll(re)) {
		const inner = m[1].replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
		if (inner) out.push(inner);
	}
	for (const m of xml.matchAll(new RegExp(`\\b${tag}\\s*=\\s*(?:"([^"]*)"|'([^']*)')`, 'g'))) out.push(m[1] ?? m[2]);
	return out;
}

function authorFindings(values) {
	const out = [];
	for (const v of values) {
		if (!v || !v.trim()) continue;
		if (EMAIL.test(v)) out.push('meta-email');
		const name = v.trim();
		if (!ALLOWED_AUTHORS.has(name.toLowerCase()) && !MACHINE_AUTHORS.some((re) => re.test(name))) out.push('meta-author');
	}
	return out;
}

function inspectPdf(bytes, signed) {
	const doc = PDFDocument.load(bytes, { ignoreEncryption: true, updateMetadata: false, throwOnInvalidObject: false });
	return doc.then((pdf) => {
		const found = [];
		const ctx = pdf.context;
		if (pdf.isEncrypted) found.push('encrypted');
		const info = ctx.lookup(ctx.trailerInfo.Info);
		if (info instanceof PDFDict) {
			for (const [, value] of info.entries()) {
				const text = decodeText(ctx.lookup(value));
				if (text !== undefined && EMAIL.test(text)) found.push('meta-email');
			}
		}
		// Field type is inheritable: a child widget may hold /V while /FT sits on its parent.
		const fieldType = (dict) => {
			for (let d = dict, depth = 0; d instanceof PDFDict && depth < 32; d = ctx.lookup(d.get(PDFName.of('Parent'))), depth++) {
				const ft = d.get(PDFName.of('FT'));
				if (ft) return ft;
			}
			return undefined;
		};
		let hasSignature = false;
		const seen = new Set();
		const visit = (obj) => {
			if (obj instanceof PDFRawStream) {
				visit(obj.dict);
				const d = obj.dict;
				if (d.get(PDFName.of('Type')) === PDFName.of('EmbeddedFile')) found.push('embedded-file');
				if (d.get(PDFName.of('Subtype')) === PDFName.of('XML') && d.get(PDFName.of('Type')) === PDFName.of('Metadata')) {
					const xml = Buffer.from(decodePDFRawStream(obj).decode()).toString('utf8');
					if (EMAIL.test(xml)) found.push('meta-email');
					found.push(...authorFindings([...xmlValues(xml, 'dc:creator'), ...xmlValues(xml, 'pdf:Author')]));
				}
				return;
			}
			if (obj instanceof PDFArray) {
				for (const v of obj.asArray()) if (!(v instanceof PDFRef)) visit(v);
				return;
			}
			if (!(obj instanceof PDFDict) || seen.has(obj)) return;
			seen.add(obj);
			const get = (k) => obj.get(PDFName.of(k));
			// Any dictionary with author keys, not only the trailer's Info: an orphaned old Info keeps its values.
			const authors = [];
			for (const [key, value] of obj.entries()) {
				if (!AUTHOR_KEYS.includes(key.asString())) continue;
				const text = decodeText(ctx.lookup(value));
				if (text !== undefined) authors.push(text);
			}
			found.push(...authorFindings(authors));
			if (get('EmbeddedFiles') || get('EF') || get('Type') === PDFName.of('EmbeddedFile')) found.push('embedded-file');
			if (get('JS') || get('JavaScript') || get('S') === PDFName.of('JavaScript')) found.push('javascript');
			const sub = get('Subtype');
			if (sub && (get('Type') === PDFName.of('Annot') || get('Rect'))) {
				if (sub === PDFName.of('FileAttachment')) found.push('embedded-file');
				else if (!CONTENT_ANNOTS.has(sub)) found.push('comment');
			}
			const v = ctx.lookup(get('V'));
			const ft = v !== undefined ? fieldType(obj) : undefined;
			if (ft) {
				if (ft === PDFName.of('Sig')) hasSignature = true;
				else {
					const text = decodeText(v);
					const empty =
						text !== undefined ? text.trim() === '' : v instanceof PDFName ? v === PDFName.of('Off') : v instanceof PDFArray ? v.size() === 0 : false;
					if (!empty) found.push('form-filled');
				}
			}
			for (const [, value] of obj.entries()) if (!(value instanceof PDFRef)) visit(value);
		};
		for (const [, obj] of ctx.enumerateIndirectObjects()) visit(obj);
		if (hasSignature !== Boolean(signed)) found.push('signature-unexpected');
		return { findings: found, signed: hasSignature };
	});
}

const MAX_REVISIONS = 32;

/**
 * Findings of every earlier revision. An incremental save appends new objects and leaves the old ones in the
 * file, so a name, form value or note "removed" that way is still in the bytes; parsing the file up to each
 * revision end sees it. A revision ends at %%EOF right after a startxref offset, not at any %%EOF bytes
 * inside a binary stream. Too many revisions count as unparsable rather than as clean.
 */
async function earlierRevisions(buf) {
	const found = [];
	const text = buf.toString('latin1');
	const ends = [...text.matchAll(/startxref\s+\d+\s+%%EOF/g)].map((m) => m.index + m[0].length);
	if (ends.length > MAX_REVISIONS) return ['unparsable'];
	for (const end of ends.slice(0, -1)) {
		try {
			const { findings } = await inspectPdf(buf.subarray(0, end), undefined);
			found.push(...findings.filter((f) => f !== 'signature-unexpected'));
		} catch {
			// A linearized first part or a partial update does not always parse on its own.
		}
	}
	return found;
}

/** Minimal ZIP reader (central directory, stored and deflate entries): enough for DOCX without a dependency. */
export function readZip(bytes) {
	const buf = Buffer.from(bytes);
	let eocd = -1;
	for (let i = buf.length - 22; i >= Math.max(0, buf.length - 65557); i--) {
		if (buf.readUInt32LE(i) === 0x06054b50) {
			eocd = i;
			break;
		}
	}
	if (eocd < 0) throw new Error('not a zip');
	const count = buf.readUInt16LE(eocd + 10);
	let p = buf.readUInt32LE(eocd + 16);
	const entries = new Map();
	for (let n = 0; n < count; n++) {
		if (buf.readUInt32LE(p) !== 0x02014b50) throw new Error('bad central directory');
		const method = buf.readUInt16LE(p + 10);
		const size = buf.readUInt32LE(p + 20);
		const nameLen = buf.readUInt16LE(p + 28);
		const extraLen = buf.readUInt16LE(p + 30);
		const commentLen = buf.readUInt16LE(p + 32);
		const local = buf.readUInt32LE(p + 42);
		const name = buf.subarray(p + 46, p + 46 + nameLen).toString('utf8');
		const dataStart = local + 30 + buf.readUInt16LE(local + 26) + buf.readUInt16LE(local + 28);
		const raw = buf.subarray(dataStart, dataStart + size);
		entries.set(name.toLowerCase(), () => (method === 0 ? raw : inflateRawSync(raw)));
		p += 46 + nameLen + extraLen + commentLen;
	}
	return entries;
}

function inspectDocx(bytes) {
	const zip = readZip(bytes);
	const text = (name) => (zip.has(name.toLowerCase()) ? zip.get(name.toLowerCase())().toString('utf8') : '');
	const found = [];
	const core = text('docProps/core.xml');
	const app = text('docProps/app.xml');
	const custom = text('docProps/custom.xml');
	if (EMAIL.test(core + app + custom)) found.push('meta-email');
	found.push(
		...authorFindings([
			...xmlValues(core, 'dc:creator'),
			...xmlValues(core, 'cp:lastModifiedBy'),
			...xmlValues(app, 'Company'),
			...xmlValues(app, 'Manager'),
		]),
	);
	const names = [...zip.keys()];
	// people.xml lists everyone who commented or edited with tracked changes.
	if (names.some((n) => /^word\/(comments\w*|people)\.xml$/.test(n))) found.push('comment');
	if (names.some((n) => n.startsWith('word/embeddings/') || /oleobject|afchunk/.test(n))) found.push('embedded-file');
	const parts = names.filter((n) => /^word\/(document|header\d*|footer\d*|footnotes|endnotes|styles)\.xml$/.test(n)).map(text).join('');
	if (/<w:altChunk\b/.test(parts)) found.push('embedded-file');
	if (/<w:(ins|del|moveFrom|moveTo|\w+PrChange)\b/.test(parts)) found.push('tracked-changes');
	if (/<w:(vanish|specVanish)\b(?![^>]*w:val="(0|false)")/.test(parts)) found.push('hidden-text');
	if (/<w:(comment(Reference|RangeStart))\b/.test(parts)) found.push('comment');
	return { findings: found };
}

const MAGIC = {
	pdf: (b) => b.subarray(0, 1024).includes(Buffer.from('%PDF-')),
	docx: (b) => b.readUInt32LE(0) === 0x04034b50,
	doc: (b) => b.subarray(0, 8).equals(Buffer.from([0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1])),
};

/** Content checks that do not depend on the registry, except for the declared signature and class. */
export async function inspectFile(name, bytes, entry = {}) {
	const buf = Buffer.from(bytes);
	const type = ext(name);
	const found = [];
	if (!EXTENSIONS.includes(type) || buf.length < 8 || !MAGIC[type](buf)) return ['type'];
	if (buf.length > MAX_BYTES) found.push('too-large');
	try {
		if (type === 'pdf') found.push(...(await inspectPdf(buf, entry.signed)).findings, ...(await earlierRevisions(buf)));
		else if (type === 'docx') found.push(...inspectDocx(buf).findings);
		else if (entry.class !== 'official' || !['none', 'metadata-cleaned'].includes(entry.changes)) found.push('doc-not-official');
	} catch {
		found.push('unparsable');
	}
	return [...new Set(found)];
}

export const CHANGES = ['none', 'metadata-cleaned', 'converted-from-word', 'printed-from-web'];

export function entryProblems(entry) {
	const ok =
		typeof entry.file === 'string' &&
		CLASSES.includes(entry.class) &&
		/^[0-9a-f]{64}$/.test(entry.sha256 ?? '') &&
		Number.isInteger(entry.bytes) &&
		typeof entry.signed === 'boolean' &&
		CHANGES.includes(entry.changes) &&
		(entry.class !== 'official' || typeof entry.source_url === 'string') &&
		(entry.class !== 'received' || typeof entry.origin === 'string');
	return ok ? [] : ['bad-entry'];
}

function reviewProblems(entry) {
	if (entry.class !== 'received') return [];
	return entry.review?.sha256 === entry.sha256 && entry.review?.date && entry.review?.by ? [] : ['review-missing'];
}

/**
 * Applies known exceptions: each one is bound to a file, its sha256 and a rule, so a changed file loses it.
 * Returns the findings left and the exceptions that no longer match anything.
 */
export function applyExceptions(results, exceptions) {
	const used = new Set();
	const left = results.map(({ file, sha, findings }) => ({
		file,
		findings: findings.filter((rule) => {
			const ex = exceptions.find((e) => e.file === file && e.sha256 === sha && e.rule === rule);
			if (ex) used.add(ex);
			return !ex;
		}),
	}));
	const stale = exceptions.filter((e) => !used.has(e));
	return { left, stale };
}

function listDocs(root) {
	const dir = join(root, DOCS_DIR);
	const out = [];
	const walk = (d) => {
		for (const name of readdirSync(d)) {
			const p = join(d, name);
			if (statSync(p).isDirectory()) walk(p);
			else out.push(relative(dir, p).split(sep).join('/'));
		}
	};
	if (existsSync(dir)) walk(dir);
	return out.sort();
}

/** Checks a set of document files against the registry: [{file, sha, findings}]. */
export async function checkFiles(files, registry, readBytes) {
	const byFile = new Map(registry.files.map((e) => [e.file, e]));
	const results = [];
	for (const file of files) {
		const bytes = readBytes(file);
		const sha = sha256(bytes);
		const entry = byFile.get(file);
		const findings = [];
		if (!entry) findings.push('not-registered');
		else {
			findings.push(...entryProblems(entry), ...reviewProblems(entry));
			if (entry.sha256 !== sha || entry.bytes !== bytes.length) findings.push('hash-mismatch');
		}
		findings.push(...(await inspectFile(file, bytes, entry ?? {})));
		results.push({ file, sha, findings: [...new Set(findings)] });
	}
	const present = new Set(files);
	for (const e of registry.files) if (!present.has(e.file)) results.push({ file: e.file, sha: e.sha256, findings: ['missing-file'] });
	return results;
}

const readJson = (path) => JSON.parse(readFileSync(path, 'utf8'));

function report(results, exceptions, { quiet = false } = {}) {
	const { left, stale } = applyExceptions(results, exceptions);
	let failures = 0;
	for (const { file, findings } of left) {
		for (const rule of findings) {
			failures++;
			const path = rule === 'outside-docs' ? file : `${DOCS_DIR}/${file}`;
			console.log(`::error file=${path}::${rule}: ${RULES[rule]}`);
		}
	}
	for (const e of exceptions.filter((x) => !stale.includes(x))) {
		console.log(`::warning file=${DOCS_DIR}/${e.file}::known exception ${e.rule}: ${e.note}`);
	}
	for (const e of stale) {
		failures++;
		console.log(`::error file=${EXCEPTIONS_PATH}::stale-exception ${e.file} ${e.rule}: ${RULES['stale-exception']}`);
	}
	const known = results.reduce((n, r) => n + r.findings.length, 0) - left.reduce((n, r) => n + r.findings.length, 0);
	if (!quiet) console.log(`docs-guard: ${results.length} files, ${failures} problems, ${known} known exceptions`);
	return failures;
}

async function checkTree(root, { reportOnly }) {
	const registry = readJson(join(root, REGISTRY_PATH));
	const exceptions = existsSync(join(root, EXCEPTIONS_PATH)) ? readJson(join(root, EXCEPTIONS_PATH)).exceptions : [];
	const results = await checkFiles(listDocs(root), registry, (f) => readFileSync(join(root, DOCS_DIR, f)));
	for (const file of trackedOutsideDocs(root)) results.push({ file, sha: '', findings: ['outside-docs'] });
	const failures = report(results, reportOnly ? [] : exceptions);
	return reportOnly ? 0 : failures;
}

/** Tracked PDF/DOCX/DOC files outside public/docs: they would be in the public repo without any check. */
function trackedOutsideDocs(root) {
	let listed;
	try {
		listed = git(['ls-files', '-z'], { cwd: root, stdio: ['ignore', 'pipe', 'ignore'] }).toString();
	} catch {
		return [];
	}
	return listed.split('\0').filter((f) => f && EXTENSIONS.includes(ext(f)) && !f.startsWith(`${DOCS_DIR}/`));
}

/**
 * The built site must not serve a document outside the registry, nor a different version of one: anything in
 * dist/docs, and any PDF/DOCX/DOC elsewhere in dist. Paths are relative to dist.
 */
export function checkDist(distDir, registry) {
	const byFile = new Map(registry.files.map((e) => [e.file, e]));
	const problems = [];
	const walk = (d) => {
		for (const name of readdirSync(d)) {
			const p = join(d, name);
			const rel = relative(distDir, p).split(sep).join('/');
			const inDocs = rel.startsWith('docs/');
			if (statSync(p).isDirectory()) walk(p);
			else if (EXTENSIONS.includes(ext(name)) || (inDocs && !/\.(html|json|txt|xml)$/.test(name))) {
				const entry = inDocs ? byFile.get(rel.slice(5)) : undefined;
				if (!entry || entry.sha256 !== sha256(readFileSync(p))) problems.push(rel);
			}
		}
	};
	if (existsSync(distDir)) walk(distDir);
	return problems;
}

const git = (args, opts = {}) => execFileSync('git', args, { maxBuffer: 256 * 1024 * 1024, ...opts });

/** Commits the remote has now (branch and tag heads present locally). Remote-tracking refs are not used: after
 * a history rewrite a stale origin/* ref still points at the old commits and would hide them. refs/pull/* are
 * left out for the same reason. null when the remote cannot be reached: then the whole history is checked. */
export function remoteHeads(remote, cwd = process.cwd()) {
	if (!remote) return null;
	let listed;
	try {
		listed = git(['ls-remote', '--heads', '--tags', remote], { cwd, stdio: ['ignore', 'pipe', 'ignore'] }).toString();
	} catch {
		return null;
	}
	const shas = [...new Set(listed.split('\n').map((l) => l.split('\t')[0]).filter(Boolean))];
	if (shas.length === 0) return [];
	const check = git(['cat-file', '--batch-check'], { cwd, input: shas.join('\n') + '\n' }).toString();
	return check
		.split('\n')
		.filter((l) => / commit /.test(l))
		.map((l) => l.split(' ')[0]);
}

const hasCommit = (sha, cwd) => {
	try {
		git(['cat-file', '-e', `${sha}^{commit}`], { cwd, stdio: 'ignore' });
		return true;
	} catch {
		return false;
	}
};

/** `git diff-tree -r -z` raw output: a header, then one path (two for renames and copies). */
export function parseDiffTree(raw) {
	const parts = raw.split('\0');
	const out = [];
	let i = 0;
	while (i < parts.length) {
		if (!parts[i].startsWith(':')) {
			i++;
			continue;
		}
		const [, , , blob, status] = parts[i].slice(1).split(' ');
		const twoPaths = status.startsWith('R') || status.startsWith('C');
		out.push({ blob, path: parts[i + (twoPaths ? 2 : 1)] });
		i += twoPaths ? 3 : 2;
	}
	return out;
}

/** Document blobs added or changed by the commits a push sends: [{commit, file, blob}]. */
export function pushedDocBlobs(stdin, cwd = process.cwd(), heads = null) {
	const ZERO = /^0+$/;
	const out = [];
	const seen = new Set();
	for (const line of stdin.split('\n')) {
		const [, localSha, , remoteSha] = line.trim().split(/\s+/);
		if (!localSha || ZERO.test(localSha)) continue;
		const known = remoteSha && !ZERO.test(remoteSha) && hasCommit(remoteSha, cwd);
		const range = known ? [localSha, `^${remoteSha}`] : [localSha, '--not', ...(heads ?? [])];
		const commits = git(['rev-list', ...range], { cwd }).toString().split('\n').filter(Boolean);
		for (const commit of commits) {
			// -m: a file added while resolving a merge shows only against each parent separately.
			const raw = git(['diff-tree', '-r', '-m', '--root', '--no-commit-id', '--diff-filter=ACMR', '-z', commit], { cwd }).toString();
			for (const { blob, path } of parseDiffTree(raw)) {
				const isDoc = path.startsWith(`${DOCS_DIR}/`) || EXTENSIONS.includes(ext(path));
				if (isDoc && !seen.has(`${blob}:${path}`)) {
					seen.add(`${blob}:${path}`);
					out.push({ commit, file: path, blob });
				}
			}
		}
	}
	return out;
}

export async function checkPush(stdin, remote, cwd = process.cwd()) {
	const blobs = pushedDocBlobs(stdin, cwd, remoteHeads(remote, cwd));
	if (blobs.length === 0) return 0;
	// Each blob is judged by the registry of the commit that introduced it: a document changed twice in one
	// push has an older version that the tip's registry no longer lists.
	const registries = new Map();
	const registryAt = (commit) => {
		if (!registries.has(commit)) {
			let reg = { files: [] };
			let exc = [];
			try {
				reg = JSON.parse(git(['show', `${commit}:${REGISTRY_PATH}`], { cwd, stdio: ['ignore', 'pipe', 'ignore'] }).toString());
			} catch {}
			try {
				exc = JSON.parse(git(['show', `${commit}:${EXCEPTIONS_PATH}`], { cwd, stdio: ['ignore', 'pipe', 'ignore'] }).toString()).exceptions;
			} catch {}
			registries.set(commit, { reg, exc });
		}
		return registries.get(commit);
	};
	let failures = 0;
	for (const { commit, file, blob } of blobs) {
		const { reg, exc } = registryAt(commit);
		const bytes = git(['cat-file', 'blob', blob], { cwd });
		const docFile = file.startsWith(`${DOCS_DIR}/`) ? file.slice(DOCS_DIR.length + 1) : null;
		const sha = sha256(bytes);
		let findings;
		if (docFile === null) findings = ['outside-docs'];
		else {
			const [r] = await checkFiles([docFile], { files: reg.files.filter((e) => e.file === docFile) }, () => bytes);
			findings = r.findings.filter((f) => f !== 'missing-file');
		}
		const left = findings.filter((rule) => !exc.some((e) => e.file === docFile && e.sha256 === sha && e.rule === rule));
		for (const rule of left) {
			failures++;
			console.error(`docs-guard: ${commit.slice(0, 10)} ${file}: ${rule}: ${RULES[rule]}`);
		}
	}
	if (failures) console.error(`docs-guard: push blocked, ${failures} problems. Register the file in ${REGISTRY_PATH} or keep it out of git.`);
	return failures;
}

async function main(argv) {
	const root = process.cwd();
	if (argv[0] === '--hash') {
		const bytes = readFileSync(argv[1]);
		console.log(JSON.stringify({ sha256: sha256(bytes), bytes: bytes.length }));
		return 0;
	}
	if (argv[0] === '--dist') {
		const problems = checkDist(argv[1] ?? 'dist', readJson(join(root, REGISTRY_PATH)));
		for (const f of problems) console.log(`::error file=${argv[1] ?? 'dist'}/${f}::built site serves a document outside the registry`);
		return problems.length;
	}
	if (argv[0] === '--push') return checkPush(readFileSync(0, 'utf8'), argv[1], root);
	return checkTree(root, { reportOnly: argv[0] === '--report' });
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
	const failures = await main(process.argv.slice(2));
	process.exit(failures ? 1 : 0);
}

export const __filename = fileURLToPath(import.meta.url);
