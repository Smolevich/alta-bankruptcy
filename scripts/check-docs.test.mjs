import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { crc32, deflateRawSync } from 'node:zlib';
import { PDFDocument, PDFHexString, PDFName, PDFString } from 'pdf-lib';
import { applyExceptions, checkDist, checkFiles, checkPush, inspectFile, parseDiffTree, pushedDocBlobs, sha256 } from './check-docs.mjs';

// Test values are synthetic: no real person, address or number.
const PERSON = 'Petar Testovic';
const EMAIL = 'petar.test@example.org';

async function pdf(edit = () => {}) {
	const doc = await PDFDocument.create();
	doc.addPage([200, 200]).drawText('Obavestenje', { x: 20, y: 100, size: 12 });
	doc.setAuthor('');
	doc.setCreator('');
	doc.setProducer('');
	await edit(doc);
	return Buffer.from(await doc.save({ useObjectStreams: true }));
}

/** Stored-or-deflated ZIP writer, enough to build a DOCX. */
function zip(files) {
	const locals = [];
	const centrals = [];
	let offset = 0;
	for (const [name, text] of Object.entries(files)) {
		const data = Buffer.from(text);
		const packed = deflateRawSync(data);
		const nameBuf = Buffer.from(name);
		const local = Buffer.alloc(30);
		local.writeUInt32LE(0x04034b50, 0);
		local.writeUInt16LE(20, 4);
		local.writeUInt16LE(8, 8);
		local.writeUInt32LE(crc32(data), 14);
		local.writeUInt32LE(packed.length, 18);
		local.writeUInt32LE(data.length, 22);
		local.writeUInt16LE(nameBuf.length, 26);
		const central = Buffer.alloc(46);
		central.writeUInt32LE(0x02014b50, 0);
		central.writeUInt16LE(20, 4);
		central.writeUInt16LE(20, 6);
		central.writeUInt16LE(8, 10);
		central.writeUInt32LE(crc32(data), 16);
		central.writeUInt32LE(packed.length, 20);
		central.writeUInt32LE(data.length, 24);
		central.writeUInt16LE(nameBuf.length, 28);
		central.writeUInt32LE(offset, 42);
		locals.push(local, nameBuf, packed);
		centrals.push(central, nameBuf);
		offset += local.length + nameBuf.length + packed.length;
	}
	const cd = Buffer.concat(centrals);
	const end = Buffer.alloc(22);
	end.writeUInt32LE(0x06054b50, 0);
	end.writeUInt16LE(Object.keys(files).length, 8);
	end.writeUInt16LE(Object.keys(files).length, 10);
	end.writeUInt32LE(cd.length, 12);
	end.writeUInt32LE(offset, 16);
	return Buffer.concat([...locals, cd, end]);
}

const docx = ({ body = '<w:p><w:r><w:t>Zahtev</w:t></w:r></w:p>', creator = '', extra = {} } = {}) =>
	zip({
		'[Content_Types].xml': '<Types/>',
		'docProps/core.xml': `<cp:coreProperties><dc:creator>${creator}</dc:creator><cp:lastModifiedBy></cp:lastModifiedBy></cp:coreProperties>`,
		'docProps/app.xml': '<Properties><Company></Company></Properties>',
		'word/document.xml': `<w:document><w:body>${body}</w:body></w:document>`,
		...extra,
	});

test('a clean official PDF passes', async () => {
	assert.deepEqual(await inspectFile('a.pdf', await pdf()), []);
});

test('an institution as PDF author passes, a person does not', async () => {
	assert.deepEqual(await inspectFile('a.pdf', await pdf((d) => d.setAuthor('AOD'))), []);
	assert.deepEqual(await inspectFile('a.pdf', await pdf((d) => d.setAuthor(PERSON))), ['meta-author']);
});

test('an email anywhere in PDF metadata is blocked', async () => {
	const found = await inspectFile('a.pdf', await pdf((d) => d.setKeywords([EMAIL])));
	assert.deepEqual(found, ['meta-email']);
});

test('a person in XMP dc:creator is blocked', async () => {
	const file = await pdf((d) => {
		const xmp = `<x:xmpmeta xmlns:x="adobe:ns:meta/"><dc:creator><rdf:Seq><rdf:li>${PERSON}</rdf:li></rdf:Seq></dc:creator></x:xmpmeta>`;
		const stream = d.context.stream(xmp, { Type: 'Metadata', Subtype: 'XML' });
		d.catalog.set(PDFName.of('Metadata'), d.context.register(stream));
	});
	assert.deepEqual(await inspectFile('a.pdf', file), ['meta-author']);
});

test('a PDF with an attached file is blocked', async () => {
	const file = await pdf((d) => d.attach(Buffer.from('JMBG 0000000000000'), 'list.txt', { mimeType: 'text/plain' }));
	assert.ok((await inspectFile('a.pdf', file)).includes('embedded-file'));
});

test('a PDF with JavaScript is blocked', async () => {
	const file = await pdf((d) => d.addJavaScript('x', 'app.alert(1)'));
	assert.ok((await inspectFile('a.pdf', file)).includes('javascript'));
});

test('a PDF with a comment annotation is blocked', async () => {
	const file = await pdf((d) => {
		const annot = d.context.obj({ Type: 'Annot', Subtype: 'Text', Rect: [10, 10, 30, 30], Contents: PDFString.of(PERSON) });
		d.getPage(0).node.addAnnot(d.context.register(annot));
	});
	assert.deepEqual(await inspectFile('a.pdf', file), ['comment']);
});

test('a filled PDF form field is blocked, an empty one passes', async () => {
	const make = (value) =>
		pdf((d) => {
			const field = d.getForm().createTextField('ime');
			field.addToPage(d.getPage(0), { x: 10, y: 10 });
			if (value) field.setText(value);
		});
	assert.deepEqual(await inspectFile('a.pdf', await make('')), []);
	assert.deepEqual(await inspectFile('a.pdf', await make(PERSON)), ['form-filled']);
});

test('a signature must match the registry flag', async () => {
	const signed = await pdf((d) => {
		const sig = d.context.register(d.context.obj({ Type: 'Sig', Filter: 'Adobe.PPKLite' }));
		const field = d.context.obj({ FT: 'Sig', Type: 'Annot', Subtype: 'Widget', Rect: [0, 0, 0, 0], V: sig });
		d.getPage(0).node.addAnnot(d.context.register(field));
	});
	assert.deepEqual(await inspectFile('a.pdf', signed, { signed: true }), []);
	assert.deepEqual(await inspectFile('a.pdf', signed, { signed: false }), ['signature-unexpected']);
	assert.deepEqual(await inspectFile('a.pdf', await pdf(), { signed: true }), ['signature-unexpected']);
});

test('a clean DOCX passes', async () => {
	assert.deepEqual(await inspectFile('a.docx', docx()), []);
});

test('a DOCX with a person as author is blocked', async () => {
	assert.deepEqual(await inspectFile('a.docx', docx({ creator: PERSON })), ['meta-author']);
});

test('a DOCX with comments is blocked', async () => {
	const file = docx({ extra: { 'word/comments.xml': `<w:comments><w:comment w:author="${PERSON}"/></w:comments>` } });
	assert.deepEqual(await inspectFile('a.docx', file), ['comment']);
});

test('a DOCX with tracked changes is blocked', async () => {
	const file = docx({ body: `<w:p><w:ins w:author="${PERSON}"><w:r><w:t>x</w:t></w:r></w:ins></w:p>` });
	assert.deepEqual(await inspectFile('a.docx', file), ['tracked-changes']);
});

test('a DOCX with hidden text is blocked', async () => {
	const file = docx({ body: `<w:p><w:r><w:rPr><w:vanish/></w:rPr><w:t>${EMAIL}</w:t></w:r></w:p>` });
	assert.deepEqual(await inspectFile('a.docx', file), ['hidden-text']);
});

test('a DOCX with an embedded object is blocked', async () => {
	const file = docx({ extra: { 'word/embeddings/oleObject1.bin': 'x' } });
	assert.deepEqual(await inspectFile('a.docx', file), ['embedded-file']);
});

test('a file whose content does not match its extension is blocked', async () => {
	assert.deepEqual(await inspectFile('a.pdf', Buffer.from('<html>not a pdf</html>')), ['type']);
	assert.deepEqual(await inspectFile('a.exe', await pdf()), ['type']);
});

test('a legacy DOC passes only as an official copy', async () => {
	const ole = Buffer.concat([Buffer.from([0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1]), Buffer.alloc(504)]);
	assert.deepEqual(await inspectFile('a.doc', ole, { class: 'official', changes: 'none' }), []);
	assert.deepEqual(await inspectFile('a.doc', ole, { class: 'own', changes: 'none' }), ['doc-not-official']);
});

const entry = (file, bytes, extra = {}) => ({
	file,
	class: 'official',
	sha256: sha256(bytes),
	bytes: bytes.length,
	source_url: 'https://www.aod.rs/x.pdf',
	changes: 'none',
	signed: false,
	...extra,
});

test('registry: unregistered, missing and changed files are reported', async () => {
	const a = await pdf();
	const b = await pdf((d) => d.setTitle('B'));
	const registry = { files: [entry('a.pdf', a), entry('gone.pdf', a)] };
	const files = { 'a.pdf': Buffer.concat([a, Buffer.from('\n')]), 'new.pdf': b };
	const results = await checkFiles(Object.keys(files), registry, (f) => files[f]);
	const by = Object.fromEntries(results.map((r) => [r.file, r.findings]));
	assert.deepEqual(by, { 'a.pdf': ['hash-mismatch'], 'new.pdf': ['not-registered'], 'gone.pdf': ['missing-file'] });
});

test('registry: a received file needs a review mark for its current hash', async () => {
	const a = await pdf();
	const base = entry('r.pdf', a, { class: 'received', source_url: null, origin: 'depositor' });
	const check = async (review) => (await checkFiles(['r.pdf'], { files: [{ ...base, review }] }, () => a))[0].findings;
	assert.deepEqual(await check(undefined), ['review-missing']);
	assert.deepEqual(await check({ date: '2026-12-10', by: 'maintainer', sha256: 'f'.repeat(64) }), ['review-missing']);
	assert.deepEqual(await check({ date: '2026-12-10', by: 'maintainer', sha256: sha256(a) }), []);
});

test('known exceptions silence only their rule for their exact hash, and go stale', () => {
	const results = [{ file: 'x.pdf', sha: 'aa', findings: ['meta-author', 'meta-email'] }];
	const exceptions = [
		{ file: 'x.pdf', sha256: 'aa', rule: 'meta-author' },
		{ file: 'x.pdf', sha256: 'bb', rule: 'meta-email' },
	];
	const { left, stale } = applyExceptions(results, exceptions);
	assert.deepEqual(left[0].findings, ['meta-email']);
	assert.deepEqual(stale, [exceptions[1]]);
});

test('the built site may serve only registered documents', async () => {
	const dir = mkdtempSync(join(tmpdir(), 'docs-guard-dist-'));
	try {
		const a = await pdf();
		mkdirSync(join(dir, 'docs'));
		writeFileSync(join(dir, 'docs', 'a.pdf'), a);
		writeFileSync(join(dir, 'docs', 'extra.pdf'), a);
		writeFileSync(join(dir, 'stray.docx'), docx());
		assert.deepEqual(checkDist(dir, { files: [entry('a.pdf', a)] }).sort(), ['docs/extra.pdf', 'stray.docx']);
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});

test('pre-push sees every document blob in the pushed commits, not only the tip', async () => {
	const dir = mkdtempSync(join(tmpdir(), 'docs-guard-git-'));
	const git = (...args) => execFileSync('git', args, { cwd: dir }).toString().trim();
	try {
		git('init', '-q', '-b', 'main');
		git('config', 'user.email', 'test@example.org');
		git('config', 'user.name', 'test');
		mkdirSync(join(dir, 'public/docs'), { recursive: true });
		writeFileSync(join(dir, 'public/docs/a.pdf'), await pdf((d) => d.setAuthor(PERSON)));
		git('add', '.');
		git('commit', '-q', '-m', 'first');
		writeFileSync(join(dir, 'public/docs/a.pdf'), await pdf());
		writeFileSync(join(dir, 'notes.docx'), docx());
		git('add', '.');
		git('commit', '-q', '-m', 'second');
		const tip = git('rev-parse', 'HEAD');
		// A stale remote-tracking ref (left after a history rewrite) must not hide the commits it points to.
		git('update-ref', 'refs/remotes/origin/main', tip);
		const blobs = pushedDocBlobs(`refs/heads/main ${tip} refs/heads/main ${'0'.repeat(40)}\n`, dir, []);
		assert.deepEqual(blobs.map((b) => b.file).sort(), ['notes.docx', 'public/docs/a.pdf', 'public/docs/a.pdf']);
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});

test('a name left in an earlier revision of an incrementally saved PDF is blocked', async () => {
	const original = await pdf((d) => d.setAuthor(PERSON));
	const doc = await PDFDocument.load(original, { updateMetadata: false });
	const infoRef = doc.context.trailerInfo.Info;
	const update = `\n${infoRef.objectNumber} 0 obj\n<< /Author (NBS) >>\nendobj\nstartxref\n0\n%%EOF\n`;
	const appended = Buffer.concat([original, Buffer.from(update, 'latin1')]);
	assert.ok((await inspectFile('a.pdf', appended)).includes('meta-author'));
});

test('a value in a child field that inherits its type from the parent is blocked', async () => {
	const file = await pdf((d) => {
		const parent = d.context.register(d.context.obj({ FT: 'Tx', T: PDFString.of('ime') }));
		const kid = d.context.obj({ Type: 'Annot', Subtype: 'Widget', Rect: [0, 0, 10, 10], Parent: parent, V: PDFHexString.fromText(PERSON) });
		d.getPage(0).node.addAnnot(d.context.register(kid));
	});
	assert.deepEqual(await inspectFile('a.pdf', file), ['form-filled']);
});

test('a shape annotation with an author is blocked as a comment', async () => {
	const file = await pdf((d) => {
		const annot = d.context.obj({ Type: 'Annot', Subtype: 'Square', Rect: [10, 10, 30, 30], T: PDFString.of(PERSON) });
		d.getPage(0).node.addAnnot(d.context.register(annot));
	});
	assert.deepEqual(await inspectFile('a.pdf', file), ['comment']);
});

test('an XMP author in attribute form is blocked', async () => {
	const file = await pdf((d) => {
		const xmp = `<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:Description pdf:Author="${PERSON}"/></x:xmpmeta>`;
		const stream = d.context.stream(xmp, { Type: 'Metadata', Subtype: 'XML' });
		d.catalog.set(PDFName.of('Metadata'), d.context.register(stream));
	});
	assert.deepEqual(await inspectFile('a.pdf', file), ['meta-author']);
});

test('a DOCX with a tracked formatting change or a people list is blocked', async () => {
	const format = docx({ body: `<w:p><w:r><w:rPr><w:b/><w:rPrChange w:author="${PERSON}"/></w:rPr><w:t>x</w:t></w:r></w:p>` });
	assert.deepEqual(await inspectFile('a.docx', format), ['tracked-changes']);
	const people = docx({ extra: { 'word/people.xml': `<w15:people><w15:person w15:author="${PERSON}"/></w15:people>` } });
	assert.deepEqual(await inspectFile('a.docx', people), ['comment']);
});

test('diff-tree parsing handles renames and paths that start with a colon', () => {
	const sha = (c) => c.repeat(40);
	const raw = [`:100644 100644 ${sha('a')} ${sha('b')} R090`, 'old.pdf', 'public/docs/new.pdf', `:000000 100644 ${sha('0')} ${sha('c')} A`, ':odd.pdf', ''].join('\0');
	assert.deepEqual(parseDiffTree(raw), [
		{ blob: sha('b'), path: 'public/docs/new.pdf' },
		{ blob: sha('c'), path: ':odd.pdf' },
	]);
});

async function withRepo(fn) {
	const dir = mkdtempSync(join(tmpdir(), 'docs-guard-push-'));
	const git = (...args) => execFileSync('git', args, { cwd: dir }).toString().trim();
	git('init', '-q', '-b', 'main');
	git('config', 'user.email', 'test@example.org');
	git('config', 'user.name', 'test');
	mkdirSync(join(dir, 'public/docs'), { recursive: true });
	mkdirSync(join(dir, 'docs'));
	try {
		await fn(dir, git);
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
}

const pushLine = (tip) => `refs/heads/main ${tip} refs/heads/main ${'0'.repeat(40)}\n`;

test('pre-push sees a document added while resolving a merge', async () => {
	await withRepo(async (dir, git) => {
		writeFileSync(join(dir, 'base.txt'), 'x');
		git('add', '.');
		git('commit', '-q', '-m', 'base');
		git('switch', '-q', '-c', 'side');
		writeFileSync(join(dir, 'side.txt'), 'x');
		git('add', '.');
		git('commit', '-q', '-m', 'side');
		git('switch', '-q', 'main');
		writeFileSync(join(dir, 'main.txt'), 'x');
		git('add', '.');
		git('commit', '-q', '-m', 'main');
		git('merge', '-q', '--no-commit', 'side');
		writeFileSync(join(dir, 'public/docs/m.pdf'), await pdf());
		git('add', '.');
		git('commit', '-q', '-m', 'merge');
		const blobs = pushedDocBlobs(pushLine(git('rev-parse', 'HEAD')), dir, []);
		assert.deepEqual(blobs.map((b) => b.file), ['public/docs/m.pdf']);
	});
});

test('pre-push judges each version by the registry of its own commit', async () => {
	await withRepo(async (dir, git) => {
		const commitVersion = async (title) => {
			const bytes = await pdf((d) => d.setTitle(title));
			writeFileSync(join(dir, 'public/docs/a.pdf'), bytes);
			writeFileSync(join(dir, 'docs/public-docs.json'), JSON.stringify({ files: [entry('a.pdf', bytes)] }));
			git('add', '.');
			git('commit', '-q', '-m', title);
		};
		await commitVersion('v1');
		await commitVersion('v2');
		assert.equal(await checkPush(pushLine(git('rev-parse', 'HEAD')), null, dir), 0);
	});
});

test('a form value emptied by an incremental save is still blocked', async () => {
	const doc = await PDFDocument.create();
	doc.addPage([200, 200]);
	const field = doc.context.obj({ Type: 'Annot', Subtype: 'Widget', FT: 'Tx', Rect: [0, 0, 10, 10], V: PDFString.of(PERSON) });
	const ref = doc.context.register(field);
	doc.getPage(0).node.addAnnot(ref);
	const original = Buffer.from(await doc.save({ useObjectStreams: false }));
	const update = `\n${ref.objectNumber} 0 obj\n<< /Type /Annot /Subtype /Widget /FT /Tx /Rect [0 0 10 10] /V () >>\nendobj\nstartxref\n0\n%%EOF\n`;
	const appended = Buffer.concat([original, Buffer.from(update, 'latin1')]);
	assert.deepEqual(await inspectFile('a.pdf', appended), ['form-filled']);
});
