// One #webpage node per page. The head node (route-data, before the body renders) cannot see the FAQ and news
// items that page components add, so the components write their part under the same @id in the body and the
// built page gets them folded into the head graph here: validators and AI readers that do not merge JSON-LD
// documents by @id otherwise see two definitions of the page, the second one without @type.
import { readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

const OPEN = '<script type="application/ld+json">';
const CLOSE = '</script>';

const isPageId = (id) => typeof id === 'string' && id.endsWith('#webpage');
const nodesOf = (doc) => (Array.isArray(doc['@graph']) ? doc['@graph'] : [doc]);

// Positions of every JSON-LD block; reading built HTML by exact tag, not sanitizing input.
function findBlocks(html) {
	const blocks = [];
	let from = 0;
	for (;;) {
		const start = html.indexOf(OPEN, from);
		if (start < 0) return blocks;
		const body = start + OPEN.length;
		const end = html.indexOf(CLOSE, body);
		if (end < 0) throw new Error('JSON-LD block without </script>');
		blocks.push({ start, end: end + CLOSE.length, doc: JSON.parse(html.slice(body, end)) });
		from = end + CLOSE.length;
	}
}

// Same key with a different value would silently lose data, so it stops the build instead.
function mergeInto(target, part) {
	for (const [key, value] of Object.entries(part)) {
		if (key === '@context') continue;
		if (key in target && JSON.stringify(target[key]) !== JSON.stringify(value)) {
			throw new Error(`${target['@id']}: conflicting "${key}" in two definitions`);
		}
		target[key] = value;
	}
}

// '<' as < keeps the JSON valid and the script element unbreakable.
const serialize = (doc) => JSON.stringify(doc).split('<').join('\\u003c');

/** Folds every extra definition of the page's #webpage (and the nodes next to it) into the head graph. */
export function mergePageJsonLd(html) {
	const blocks = findBlocks(html);
	const head = blocks.find((b) => nodesOf(b.doc).some((n) => isPageId(n['@id']) && n['@type']));
	if (!head || !Array.isArray(head.doc['@graph'])) return html;
	const page = head.doc['@graph'].find((n) => isPageId(n['@id']) && n['@type']);
	const extra = blocks.filter((b) => b !== head && nodesOf(b.doc).some((n) => n['@id'] === page['@id']));
	// A component writing under another page's id (wrong slug) would leave an untyped page node behind.
	const stray = blocks.flatMap((b) => nodesOf(b.doc)).find((n) => isPageId(n['@id']) && n['@id'] !== page['@id']);
	if (stray) throw new Error(`${stray['@id']}: page node that is not this page's ${page['@id']}`);
	if (!extra.length) return html;
	for (const block of extra) {
		for (const node of nodesOf(block.doc)) {
			if (node['@id'] === page['@id']) mergeInto(page, node);
			else head.doc['@graph'].push(node);
		}
	}
	const replaced = new Map([[head, `${OPEN}${serialize(head.doc)}${CLOSE}`], ...extra.map((b) => [b, ''])]);
	let out = '';
	let pos = 0;
	for (const b of blocks) {
		if (!replaced.has(b)) continue;
		out += html.slice(pos, b.start) + replaced.get(b);
		pos = b.end;
	}
	return out + html.slice(pos);
}

function htmlFiles(dir) {
	return readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
		e.isDirectory() ? htmlFiles(join(dir, e.name)) : e.name.endsWith('.html') ? [join(dir, e.name)] : [],
	);
}

export function mergeJsonLdInDist({ distDir, log }) {
	let changed = 0;
	for (const file of htmlFiles(distDir)) {
		const html = readFileSync(file, 'utf8');
		const merged = mergePageJsonLd(html);
		if (merged === html) continue;
		writeFileSync(file, merged);
		changed++;
	}
	log(`JSON-LD: one #webpage node on ${changed} pages with page components`);
}
