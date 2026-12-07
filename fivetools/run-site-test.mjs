/**
 * run-site-test.mjs: run one of 5etools' own data tests against a checkout.
 *
 * Usage: node run-site-test.mjs <5etools-root> <test-name>
 *   test-name is a file in <root>/test/ without ".js", for example "test-json".
 *
 * The tests in test/test-all.js expect the same three globals to be loaded first and export a
 * default promise that resolves to true on a pass. Exit code 0 = pass, 1 = fail.
 */
import path from "node:path";
import {pathToFileURL} from "node:url";

const [rootArg, testName] = process.argv.slice(2);
if (!rootArg || !testName) {
	console.error("usage: node run-site-test.mjs <5etools-root> <test-name>");
	process.exit(2);
}
const root = path.resolve(rootArg);
process.chdir(root);
for (const mod of ["js/parser.js", "js/utils.js", "js/utils-config.js"]) {
	await import(pathToFileURL(path.join(root, mod)).href);
}
const isPass = await (await import(pathToFileURL(path.join(root, "test", `${testName}.js`)).href)).default;
process.exit(isPass ? 0 : 1);
