/**
 * strip-2024.mjs: remove every 2024-edition source from the data of a 5etools checkout.
 *
 * Usage:
 *   node strip-2024.mjs <5etools-root> [--write] [--report FILE] [--partnered-editions FILE]
 *   node strip-2024.mjs <5etools-root> --brew FILE [--extra-2024 SRC,SRC] [--write] [--report FILE]
 *
 * Without --write the script changes nothing and only reports. The bin/fivetools CLI runs it,
 * then runs 5etools' own generators and tests; read fivetools/README.md first.
 *
 * What counts as 2024: every source that 5etools' own SourceUtil.isClassicSource() rejects
 * (published on or after the 2024 Player's Handbook), plus any book or adventure in
 * books.json/adventures.json with a later publication date. A book that upstream adds in a later
 * release is classified with no change here.
 *
 * What the script does, in order:
 *   1. Removes each entity whose source, inherits.source or parent source (classSource,
 *      subclassSource, raceSource, parentSource) is a 2024 source. This also removes the
 *      2014 subclasses that 5etools copies onto the 2024 classes.
 *   2. Removes 2024 keys from the source-keyed index files and deletes the files they named,
 *      plus the book/adventure text files of removed books and adventures.
 *   3. Removes references to removed entities from what remains: reprintedAs, otherSources,
 *      additionalSources, referenceSources, and link tags such as {@spell fireball|XPHB}
 *      (replaced by their plain display text).
 *   4. Removes each redirect to a 2024 entity from data/generated/gendata-tag-redirects.json.
 *      The site and its generators use these redirects to turn a 2014 link into a 2024 one.
 *   5. Filters search/index-partnered.json, when an editions map is given, so that 2024-edition
 *      partnered books, and partnered subclasses copied onto the 2024 classes, do not show in
 *      the search bar.
 *   6. Scans everything that remains for any 2024 reference and records it as residue.
 *
 * INVARIANTS
 * - Only a file whose content changes is written, and it is written with 5etools' own
 *   CleanUtil.getCleanJson, so a git diff shows only the strip.
 * - Writes only under data/ and to search/index-partnered.json. Never touches homebrew/,
 *   prerelease/, img/ or js/.
 * - Idempotent: a second run on stripped data finds nothing to remove.
 * - The classifier must call PHB, DMG and MM classic and XPHB 2024, or the run stops before it
 *   writes anything.
 */
import fs from "node:fs";
import path from "node:path";
import {pathToFileURL} from "node:url";

const argv = process.argv.slice(2);
const argValue = name => {
	const ix = argv.indexOf(name);
	return ix >= 0 ? argv[ix + 1] : null;
};
if (!argv[0] || argv[0].startsWith("--")) {
	console.error("usage: node strip-2024.mjs <5etools-root> [--write] [--report FILE] [--partnered-editions FILE]");
	process.exit(2);
}
const ROOT = path.resolve(argv[0]);
const IS_WRITE = argv.includes("--write");
// Resolve both paths before the chdir below.
const REPORT_PATH = argValue("--report") ? path.resolve(argValue("--report")) : null;
const PARTNERED_EDITIONS_PATH = argValue("--partnered-editions") ? path.resolve(argValue("--partnered-editions")) : null;
// Brew mode: strip one homebrew file (2024 entities, and references to 2024 sources) instead of data/.
const BREW_PATH = argValue("--brew") ? path.resolve(argValue("--brew")) : null;
// More 2024 source codes, for example the 2024 edition of a brew ("24GriffonsSaddlebag1").
const EXTRA_2024 = (argValue("--extra-2024") || "").split(",").map(it => it.trim()).filter(Boolean);

process.chdir(ROOT);
for (const mod of [
	"js/parser.js",
	"js/utils.js",
	"js/utils-ui.js",
	"js/utils-config.js",
	"js/render.js",
	"js/render-dice.js",
	"js/hist.js",
	"js/utils-dataloader.js",
	"js/filter.js",
	"js/utils-brew.js",
]) {
	await import(pathToFileURL(path.join(ROOT, mod)).href);
}

/* ---------------------------------------- classifier ---------------------------------------- */

const readJson = rel => JSON.parse(fs.readFileSync(path.join(ROOT, rel), "utf-8"));

const MOD = new Map(); // lower-case source code -> source code as written
for (const src of Object.keys(Parser.SOURCE_JSON_TO_FULL)) {
	if (!SourceUtil.isClassicSource(src)) MOD.set(src.toLowerCase(), src);
}
const XPHB_DATE = Parser.sourceJsonToDate(Parser.SRC_XPHB);
for (const [rel, prop] of [["data/books.json", "book"], ["data/adventures.json", "adventure"]]) {
	for (const it of readJson(rel)[prop] || []) {
		if (!it.published || it.published < XPHB_DATE) continue;
		for (const code of [it.source, it.id]) if (code) MOD.set(code.toLowerCase(), code);
	}
}
for (const src of EXTRA_2024) MOD.set(src.toLowerCase(), src);
for (const classic of ["phb", "dmg", "mm", "xge", "tce"]) {
	if (MOD.has(classic)) throw new Error(`Classifier error: "${classic}" was classified as 2024. Nothing written.`);
}
if (!MOD.has("xphb")) throw new Error(`Classifier error: "XPHB" was not classified as 2024. Nothing written.`);

const isMod = s => typeof s === "string" && MOD.has(s.trim().toLowerCase());
const uidIsMod = uid => typeof uid === "string" && uid.split("|").slice(1).some(isMod);
/**
 * A page hash that names a 2024 source in any part: "attack_xphb", "fighter_xphb,state:...", or a
 * subclass feature on a 2024 class, "experiments_barbarian_xphb_experiment_brew_3_brew".
 */
const hashIsMod = hash => {
	if (typeof hash !== "string") return false;
	let first = hash.split(",")[0];
	try { first = decodeURIComponent(first); } catch { /* keep the raw text */ }
	return first.split("_").some(isMod);
};

/** An entity is 2024 if its own source or the source of its parent is 2024. */
const entIs2024 = ent => {
	if (!ent || typeof ent !== "object" || Array.isArray(ent)) return false;
	if (isMod(ent.inherits?.source)) return true;
	for (const [k, v] of Object.entries(ent)) {
		if (typeof v === "string" && /source$/i.test(k) && isMod(v)) return true;
	}
	return false;
};

/* ---------------------------------------- reference cleanup ---------------------------------------- */

const LINK_TAGS = new Set(Renderer.tag.TAGS.filter(it => it.defaultSource).map(it => it.tagName));
const RE_TAG_INNER = /\{@(\w+) ([^{}]*?)\}/g;
const REF_LIST_KEYS = ["otherSources", "additionalSources", "referenceSources"];

const stats = {
	entitiesRemoved: {},
	filesDeleted: [],
	filesChanged: [],
	indexKeysRemoved: {},
	reprintedAsRemoved: 0,
	sourceRefsRemoved: 0,
	tagsUnlinked: 0,
	embeddedRemoved: 0,
	embeddedSamples: [],
	tagSamples: [],
	spellListEntriesRemoved: 0,
	redirectsRemoved: 0,
	partneredEntriesRemoved: 0,
	partneredSourcesRemoved: [],
	emptiedProps: [],
	residue: [],
};
const bump = (obj, key, n = 1) => { obj[key] = (obj[key] || 0) + n; };

const fixString = str => {
	if (!str.includes("{@")) return str;
	return str.replace(RE_TAG_INNER, (original, tag, text) => {
		let isDrop = false;
		if (LINK_TAGS.has(tag)) {
			const meta = Renderer.utils.getTagMeta(`@${tag}`, text);
			isDrop = isMod(meta?.source) || (meta?.others || []).some(isMod);
		} else if (tag === "book" || tag === "adventure") {
			isDrop = isMod(Renderer.splitTagByPipe(text)[1]);
		}
		if (!isDrop) return original;
		const plain = (tag === "book" || tag === "adventure") ? Renderer.splitTagByPipe(text)[0] : Renderer.stripTags(original);
		stats.tagsUnlinked++;
		if (stats.tagSamples.length < 25) stats.tagSamples.push(`${original} -> ${plain}`);
		return plain;
	});
};

/** A bare uid string such as "A|XPHB" or "2H|XPHB" (no text, no tags) that names a 2024 entity. */
const isBareModUid = str => !/[{}]/.test(str) && uidIsMod(str);

/** A 2024 block inside a remaining entity: {"type": "statblock", "source": "XPHB"}, {"type": "A|XPHB"}, and so on. */
const isEmbedded2024 = (obj, {isDeep}) => {
	if (!obj || typeof obj !== "object" || Array.isArray(obj)) return false;
	if (entIs2024(obj)) return true;
	if (Object.values(obj).some(v => typeof v === "string" && isBareModUid(v))) return true;
	// Foundry automation data nests its uids (activities[].consumption.targets[].target.uid).
	if (isDeep) return JSON.stringify(obj).split("\"").some(s => s.includes("|") && isBareModUid(s));
	return false;
};

const CONTENT_KEYS = new Set(["entries", "items", "rows"]);
const noteRemoved = (v, why) => {
	stats.embeddedRemoved++;
	if (stats.embeddedSamples.length < 600) {
		stats.embeddedSamples.push({file: currentFile, why, value: (typeof v === "string" ? v : JSON.stringify(v)).slice(0, 200)});
	}
};

/**
 * Cleans node in place and returns true when the cleanup left it with no content, so that the
 * caller removes it too. "No content" is an array or object that the cleanup emptied, or a typed
 * block ({"type": "entries", ...}) that lost its entries, items or rows. Without this, the schema
 * rejects leftovers such as "genTables": {} and {"type": "entries", "entries": []}.
 * Children are cleaned first, so a deep match removes the innermost element that holds it.
 */
const cleanRefs = (node, {isDeep = false} = {}) => {
	if (Array.isArray(node)) {
		if (!node.length) return false;
		const kept = [];
		let isChanged = false;
		for (const v of node) {
			if (typeof v === "string") {
				const fixed = fixString(v);
				if (isBareModUid(fixed)) { noteRemoved(fixed, "2024 uid"); isChanged = true; continue; }
				if (fixed !== v) isChanged = true;
				kept.push(fixed);
				continue;
			}
			if (v && typeof v === "object") {
				const isEmptied = cleanRefs(v, {isDeep});
				if (isEmbedded2024(v, {isDeep})) { noteRemoved(v, "2024 block"); isChanged = true; continue; }
				if (isEmptied) { noteRemoved(v, "emptied by the strip"); isChanged = true; continue; }
			}
			kept.push(v);
		}
		if (isChanged) node.splice(0, node.length, ...kept);
		return node.length === 0;
	}
	if (!node || typeof node !== "object") return false;
	const keyCount = Object.keys(node).length;
	if (!keyCount) return false;

	if (Array.isArray(node.reprintedAs)) {
		const kept = node.reprintedAs.filter(r => !(uidIsMod(typeof r === "string" ? r : r?.uid) || r?.edition === "one"));
		stats.reprintedAsRemoved += node.reprintedAs.length - kept.length;
		if (kept.length) node.reprintedAs = kept;
		else delete node.reprintedAs;
	}
	for (const k of REF_LIST_KEYS) {
		if (!Array.isArray(node[k])) continue;
		const kept = node[k].filter(r => !isMod(typeof r === "string" ? r : r?.source));
		stats.sourceRefsRemoved += node[k].length - kept.length;
		if (kept.length) node[k] = kept;
		else delete node[k];
	}
	let isHollow = false;
	for (const [k, v] of Object.entries(node)) {
		if (typeof v === "string") { node[k] = fixString(v); continue; }
		if (!v || typeof v !== "object" || !cleanRefs(v, {isDeep})) continue;
		delete node[k];
		if (CONTENT_KEYS.has(k) && typeof node.type === "string") isHollow = true;
	}
	return isHollow || Object.keys(node).length === 0;
};

/* ---------------------------------------- residue scan ---------------------------------------- */

const RE_HASH_SRC = /_([a-z0-9-]+)(?=[,"#\s]|$)/gi;
const scanResidue = (node, rel, ptr) => {
	if (stats.residue.length >= 400) return;
	if (typeof node === "string") {
		if (node.includes("|") && node.split("|").slice(1).some(isMod)) stats.residue.push({file: rel, at: ptr, value: node.slice(0, 160)});
		else if (/\{@(5etools|filter|link) /.test(node)) {
			for (const m of node.matchAll(/\{@(?:5etools|filter|link) [^}]*\}/g)) {
				const tagText = m[0].toLowerCase();
				const hits = [...tagText.matchAll(RE_HASH_SRC)].map(x => x[1]).filter(isMod);
				if (hits.length || /source=([^;|}]*)/.exec(tagText)?.[1]?.split(/[,~]/).some(isMod)) stats.residue.push({file: rel, at: ptr, value: m[0].slice(0, 160)});
			}
		}
		return;
	}
	if (Array.isArray(node)) { node.forEach((v, i) => scanResidue(v, rel, `${ptr}[${i}]`)); return; }
	if (!node || typeof node !== "object") return;
	for (const [k, v] of Object.entries(node)) {
		if (typeof v === "string" && /source$/i.test(k) && isMod(v)) stats.residue.push({file: rel, at: `${ptr}.${k}`, value: v});
		else if (typeof v === "string" && k === "source" && isMod(v)) stats.residue.push({file: rel, at: `${ptr}.${k}`, value: v});
		else scanResidue(v, rel, `${ptr}.${k}`);
	}
};

/* ---------------------------------------- file walk ---------------------------------------- */

const writeJson = (rel, data) => {
	if (IS_WRITE) fs.writeFileSync(path.join(ROOT, rel), CleanUtil.getCleanJson(data, {isFast: true}), "utf-8");
};
const deleteFile = rel => {
	if (!fs.existsSync(path.join(ROOT, rel))) return;
	stats.filesDeleted.push(rel);
	if (IS_WRITE) fs.unlinkSync(path.join(ROOT, rel));
};
const listJson = dir => fs.readdirSync(path.join(ROOT, dir), {withFileTypes: true}).flatMap(d => {
	const rel = path.posix.join(dir, d.name);
	if (d.isDirectory()) return listJson(rel);
	return d.name.endsWith(".json") ? [rel] : [];
});

const SOURCE_KEYED_INDEXES = new Set([
	"data/bestiary/index.json",
	"data/bestiary/fluff-index.json",
	"data/spells/index.json",
	"data/spells/fluff-index.json",
]);
const toDelete = new Set();

let currentFile = null;

if (BREW_PATH) {
	currentFile = BREW_PATH;
	const brew = JSON.parse(fs.readFileSync(BREW_PATH, "utf-8"));
	const before = JSON.stringify(brew);
	for (const [prop, arr] of Object.entries(brew)) {
		if (prop === "_meta" || !Array.isArray(arr)) continue;
		const kept = arr.filter(e => !entIs2024(e));
		if (kept.length !== arr.length) bump(stats.entitiesRemoved, prop, arr.length - kept.length);
		brew[prop] = kept;
		kept.forEach((e, i) => { if (typeof e === "string") kept[i] = fixString(e); else cleanRefs(e); });
	}
	const isChanged = JSON.stringify(brew) !== before;
	if (isChanged && IS_WRITE) fs.writeFileSync(BREW_PATH, CleanUtil.getCleanJson(brew, {isFast: true}), "utf-8");
	for (const [prop, arr] of Object.entries(brew)) if (prop !== "_meta") scanResidue(arr, path.basename(BREW_PATH), `$.${prop}`);
	const out = {
		brew: BREW_PATH,
		isWrite: IS_WRITE,
		isChanged,
		entitiesRemoved: stats.entitiesRemoved,
		reprintedAsRemoved: stats.reprintedAsRemoved,
		sourceRefsRemoved: stats.sourceRefsRemoved,
		tagsUnlinked: stats.tagsUnlinked,
		embeddedRemoved: stats.embeddedRemoved,
		residue: stats.residue,
	};
	if (REPORT_PATH) fs.writeFileSync(REPORT_PATH, `${JSON.stringify(out, null, "\t")}\n`, "utf-8");
	console.log(JSON.stringify({...out, residue: out.residue.length}));
	process.exit(0);
}

// Books and adventures first, so their text files are marked for deletion before the walk.
for (const [rel, prop, dir, prefix] of [
	["data/books.json", "book", "data/book", "book"],
	["data/adventures.json", "adventure", "data/adventure", "adventure"],
]) {
	for (const it of readJson(rel)[prop] || []) {
		if (entIs2024(it)) toDelete.add(`${dir}/${prefix}-${String(it.id).toLowerCase()}.json`);
	}
}
// Then the source-keyed index files.
for (const rel of SOURCE_KEYED_INDEXES) {
	const idx = readJson(rel);
	for (const [src, file] of Object.entries(idx)) {
		if (isMod(src)) toDelete.add(path.posix.join(path.posix.dirname(rel), file));
	}
}

for (const rel of listJson("data")) {
	if (toDelete.has(rel)) continue;
	currentFile = rel;
	const raw = fs.readFileSync(path.join(ROOT, rel), "utf-8");
	const data = JSON.parse(raw);
	if (!data || typeof data !== "object") continue;
	// Compare content, not text: the generators write data/generated/ in their own format.
	const before = JSON.stringify(data);

	if (SOURCE_KEYED_INDEXES.has(rel)) {
		for (const src of Object.keys(data)) {
			if (!isMod(src)) continue;
			delete data[src];
			bump(stats.indexKeysRemoved, rel);
		}
	} else if (rel === "data/spells/sources.json") {
		for (const src of Object.keys(data)) {
			if (isMod(src)) { delete data[src]; bump(stats.indexKeysRemoved, rel); continue; }
			for (const spell of Object.values(data[src])) {
				for (const [listKey, list] of Object.entries(spell)) {
					if (!Array.isArray(list)) continue;
					const kept = list.filter(e => !entIs2024(e));
					stats.spellListEntriesRemoved += list.length - kept.length;
					if (kept.length) spell[listKey] = kept;
					else delete spell[listKey];
				}
			}
		}
	} else if (rel === "data/generated/gendata-tag-redirects.json") {
		// {page: {hash: target}}, where target is a hash or {page, hash}.
		for (const [page, lookup] of Object.entries(data)) {
			if (!lookup || typeof lookup !== "object") continue;
			for (const [hash, target] of Object.entries(lookup)) {
				const hashNxt = typeof target === "string" ? target : target?.hash;
				if (!hashIsMod(hashNxt) && !hashIsMod(hash)) continue;
				delete lookup[hash];
				stats.redirectsRemoved++;
			}
			if (!Object.keys(lookup).length) delete data[page];
		}
	} else if (!Array.isArray(data)) {
		for (const [prop, arr] of Object.entries(data)) {
			if (!Array.isArray(arr) || prop === "_meta") continue;
			const kept = arr.filter(e => !entIs2024(e));
			if (kept.length === arr.length) continue;
			bump(stats.entitiesRemoved, `${rel} :: ${prop}`, arr.length - kept.length);
			// Kept as an empty list: the site reads these props as lists. The schema's minItems check
			// fails on them, and bin/fivetools accepts exactly these failures.
			if (!kept.length) stats.emptiedProps.push({file: rel, prop});
			data[prop] = kept;
		}
	}

	// Clean inside each remaining top-level entity. A top-level entity is removed only by entIs2024 above.
	const isDeep = /foundry/.test(rel);
	for (const [k, v] of Object.entries(data)) {
		if (typeof v === "string") data[k] = fixString(v);
		else if (Array.isArray(v)) v.forEach((e, i) => { if (typeof e === "string") v[i] = fixString(e); else cleanRefs(e, {isDeep}); });
		else cleanRefs(v, {isDeep});
	}
	scanResidue(data, rel, "$");

	if (JSON.stringify(data) !== before) {
		stats.filesChanged.push(rel);
		writeJson(rel, data);
	}
}
for (const rel of toDelete) deleteFile(rel);

/* ---------------------------------------- partnered search index ---------------------------------------- */

if (PARTNERED_EDITIONS_PATH) {
	// {sourceJson: "classic" | "one"} built by bin/fivetools from the homebrew repo's own index.
	const editions = JSON.parse(fs.readFileSync(PARTNERED_EDITIONS_PATH, "utf-8"));
	const rel = "search/index-partnered.json";
	const raw = fs.readFileSync(path.join(ROOT, rel), "utf-8");
	const idx = JSON.parse(raw);
	const srcByIx = Object.fromEntries(Object.entries(idx.m.s).map(([src, ix]) => [ix, src]));
	const drop = new Set(Object.entries(idx.m.s).filter(([src]) => editions[src] === "one").map(([, ix]) => ix));
	stats.partneredSourcesRemoved = [...drop].map(ix => srcByIx[ix]).sort();
	// An entry names its source by index ("s": 3) or in full ("s": "CrookedMoon24").
	const srcOf = it => typeof it.s === "number" ? srcByIx[it.s] : it.s;
	// Also drop entries that open a 2024 page, such as a 2014 partnered subclass that 5etools
	// copied onto a 2024 class ("u": "fighter_xphb,state:sub_...", or the subclass features).
	const kept = idx.x.filter(it => !drop.has(it.s) && editions[srcOf(it)] !== "one" && !hashIsMod(it.u) && !hashIsMod(it.uh));
	stats.partneredEntriesRemoved = idx.x.length - kept.length;
	if (kept.length !== idx.x.length) {
		idx.x = kept;
		// The site re-IDs these entries on load, so gaps in "id" are harmless.
		const out = JSON.stringify(idx);
		if (IS_WRITE) fs.writeFileSync(path.join(ROOT, rel), out, "utf-8");
		stats.filesChanged.push(rel);
	}
}

/* ---------------------------------------- report ---------------------------------------- */

const report = {
	root: ROOT,
	isWrite: IS_WRITE,
	sources2024: [...new Set(MOD.values())].sort(),
	...stats,
	totals: {
		entitiesRemoved: Object.values(stats.entitiesRemoved).reduce((a, b) => a + b, 0),
		filesDeleted: stats.filesDeleted.length,
		filesChanged: stats.filesChanged.length,
		residue: stats.residue.length,
	},
};
if (REPORT_PATH) fs.writeFileSync(REPORT_PATH, `${JSON.stringify(report, null, "\t")}\n`, "utf-8");
console.log(JSON.stringify(report.totals));
console.log(`reprintedAs removed: ${stats.reprintedAsRemoved}; source refs removed: ${stats.sourceRefsRemoved}; tags unlinked: ${stats.tagsUnlinked}; embedded 2024 blocks removed: ${stats.embeddedRemoved}; spell-list entries removed: ${stats.spellListEntriesRemoved}; redirects removed: ${stats.redirectsRemoved}; partnered entries removed: ${stats.partneredEntriesRemoved}`);
if (stats.residue.length) {
	console.log(`RESIDUE (${stats.residue.length}${stats.residue.length >= 400 ? "+" : ""}):`);
	for (const r of stats.residue.slice(0, 40)) console.log(`  ${r.file} ${r.at} = ${r.value}`);
}
