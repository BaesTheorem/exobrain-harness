# fivetools

`fivetools` keeps a self-hosted [5etools](https://github.com/5etools-mirror-3/5etools-src) server 2014-only, and installs homebrew on it.

The strip removes each source that 5etools itself calls 2024-edition: each source published on or after the 2024 Player's Handbook (2024-09-17). A book that upstream adds in a subsequent release gets the same treatment, with no change to this tool. The 2014 content stays and keeps its links.

## Two checkouts

| Checkout | Path | Contents | Used by |
| --- | --- | --- | --- |
| Mirror | `~/My Drive/5etools` | Upstream, with all of the data. | Tools that read the data, for example the D&D sheet tests. |
| Site | `~/Documents/5etools-2014` (or `$FIVETOOLS_SITE`) | A clone of the mirror, with the 2024 content stripped. | The server on port 5050. |

The D&D sheet tests need the mirror to keep the 2024 entries. They compare each item text with its 2014 and 2024 versions to find 2024 text in the sheet. Thus `fivetools` never changes the mirror. It changes only a site that `fivetools init` made, which has the marker file `.fivetools-site.json`.

The site is a `git clone --shared` of the mirror on a detached commit. Its `img/` and `node_modules/` are links to the folders in the mirror. A pre-commit hook in the site refuses commits.

## Commands

| Command | What it does |
| --- | --- |
| `fivetools init` | Makes the site from the mirror: the clone, the links, the mirror's homebrew, the hook and the marker. |
| `fivetools update` | Moves the site to the mirror's commit and keeps the list of installed brews. Then it does `strip-2024`. |
| `fivetools status` | Shows the upstream version, the strip status, and the installed homebrew. |
| `fivetools strip-2024` | Restores the owned files to upstream, then strips the 2024 content and patches the site. Then it regenerates the data, rebuilds `sw.js`, and runs the checks. |
| `fivetools strip-2024 --dry-run` | Reports what the strip finds. It writes nothing. |
| `fivetools restore` | Replaces the owned files with their upstream versions. The 2024 content is then live again. |
| `fivetools test` | Runs the checks again on the current files. |
| `fivetools smoke [--base URL]` | Opens the site in a headless browser and examines what a visitor sees. The server must operate. |
| `fivetools sw` | Rebuilds `sw.js`. Use it after a manual change to a served file. |
| `fivetools brew search TERM` | Finds brews in the homebrew repository by name, author or abbreviation. |
| `fivetools brew add TERM_OR_PATH [--as FILE] [--part SOURCE]` | Downloads a 2014 brew, strips its 2024 references, installs it, and rebuilds `sw.js`. `--part` keeps only the entries of one source of the file. |
| `fivetools brew list` | Shows the installed brews. |

## Setup

Do these steps one time:

1. Run `fivetools init`.
2. Run `fivetools strip-2024`.
3. Set `WorkingDirectory` of the launchd job `com.exobrain.5etools-server` to the site, then load the job again.
4. Set `TOOLS_DIR` in `/Applications/5eTools.app/Contents/MacOS/launch` to the site.
5. Run `fivetools smoke`.

## Update procedure

Do these steps when upstream releases a new version:

1. Run `git pull` in the mirror.
2. Run `fivetools update`.
3. Make sure that the server runs, then run `fivetools smoke`.
4. In the browser, reload the site when it shows the update notice.

If a check fails, the command stops with exit code 1. Then read the output before you use the site. The run also stops when the target text of a JS patch is not in its upstream file. This occurs when upstream changes that file, and then the patch needs new target text.

## What the strip changes

The strip changes only the owned paths: `data/`, `search/`, and the JS files in the `OWNED` list of `fivetools.py`. It also rebuilds `sw.js` and `sw-injector.js`, which git ignores.

In `data/` and `search/`, `strip-2024.mjs` does these tasks:

- It removes each entity from a 2024 source, and each entity with a 2024 parent (for example, a 2014 subclass copied onto a 2024 class).
- It deletes the text files of the 2024 books and adventures, and the per-source data files of the 2024 sources.
- It removes references to removed entities from the entities that stay: `reprintedAs`, `otherSources`, `additionalSources`, `referenceSources`, and link tags. A link tag becomes its plain display text.
- It removes each redirect to a 2024 entity from `data/generated/gendata-tag-redirects.json`. The site and its generators use these redirects to change a 2014 link into a 2024 link.
- It removes 2024-edition partnered brews from the search index. It also removes the partnered subclasses and subclass features that 5etools attached to the 2024 classes.

The JS patches remove the 2024 behavior that does not come from data:

- The 2014 core books are not marked as legacy. The search hid legacy results by default.
- The site style is 2014 only. The 2024 style changed 2014 species and backgrounds to the 2024 rules.
- Magic variants with no edition (for example, Hellfire Weapon) apply to the 2014 base weapons.
- The Bastions menu entry is removed, because bastions are only in the 2024 DMG.
- The homebrew loader does not copy homebrew subclasses onto the 2024 classes, and does not add the 2024 classes to homebrew spells.
- The homebrew and prerelease loaders do not load a 2024-edition brew (`_meta.edition` is `one`). A browser can keep such a brew from before the strip. Such a brew can name 2024 books in `_meta.dependencies`, and the site cannot load those books. Before this patch, the first error made the site show no brews, the server's own brews included. The brew stays in the Manage Homebrew list, where you can delete it.
- The Loot Generator has no 2024 treasure tab and no 2024 magic item themes.
- The encounter builder has no 2024 encounter rules.

Then `node/generate-all.js` regenerates the generated data and the search index from the stripped data.

## The service worker

The site registers a service worker (`sw.js`). It keeps each page, script and data file in the browser cache. It identifies each file by the hash that the file had at the last build of `sw.js`. Thus that browser does not show a changed file until `fivetools` builds `sw.js` again.

Each `fivetools` command that changes a served file rebuilds `sw.js`. The new worker starts on the next page load, and the site then shows an update notice. Reload the page to see the new files.

The rebuild uses upstream's `node/build-sw.mjs` with one change: `img/` is not in the manifest. Upstream hashes each image in `img/` (approximately 6 GB) at each build. The browser then gets images directly from the local server.

If you add a brew or change a file by hand, run `fivetools sw`.

## Checks

| Check | Gate | What it finds |
| --- | --- | --- |
| Re-scan | yes | Runs the strip again without `--write`, after the regeneration. It must find nothing to remove. |
| Text scan | yes | Finds each 2024 source code as a separate word in `data/`, `search/` and the installed brews. It is a text search, and it does not use the strip rules. `SWEEP_ALLOW` in `fivetools.py` records the permitted hits: the site release notes, and the recipe pictures below. |
| `test-tags` | yes | Each link tag resolves to an entity. |
| `test-json` | yes | Each data file passes the schema. |
| `test-misc`, `test-multisource`, `test-adventure-book-contents` | yes | Upstream data tests. |
| `test-foundry` | no | Fails after the strip: upstream defines some scale values (for example, the Martial Arts die) only on the 2024 classes. The Foundry data feeds only the Plutonium importer, not the site. |
| `fivetools smoke` | separate command | List pages, search, and the Loot Generator in headless Chromium: no 2024 rows, no "(2024)" or "('24)" text, no error notices, no request errors, no script errors. Known 2014 entries show with the default filters, and each brew shows rows. If a browser saved a 2024-edition brew, it shows the installed brews and not the 2024 brew. |

The `test-json` gate permits one type of error: a `minItems` error on a list that the strip emptied on purpose. The marker file records these lists in `emptiedProps`.

## Homebrew

`fivetools brew add` refuses a 2024-edition brew. It also strips the brew's references to 2024 sources, which include the 2024 edition of the same brew. Many 2014 brews name their 2024 edition in `reprintedAs`, and the site then hides each entry as "Reprinted".

Some files hold two editions of one book, each as a separate source, and the file is marked as a 2024 edition. `--part` installs the 2014 part as a 2014-edition brew:

```
fivetools brew add "collection/Avantris; Crooked Moon.json" --part CrookedMoon14 --as Crooked-Moon-2014.json
```

The 2014 part can name entries that the file has only in the 2024 part. If such an entry is not a monster and not a `_copy`, the command copies it into the 2014 part (The Crooked Moon: 12 origin feats that its 2014 backgrounds give). Other links to the 2024 part become plain text, for example the Grim, a creature that one 2014 subclass summons. The ledger records the part.

To add a brew by hand:

1. Put the JSON file in `homebrew/`. The file name must not contain spaces.
2. Add the file name to `toImport` in `homebrew/index.json`.
3. Run `fivetools sw`.

## What stays

- The mirror keeps all of the 2024 content, for the tools that read it. The server does not use the mirror.
- The image files of the 2024 books stay in `img/`. No page refers to them.
- 14 recipes from the two Heroes' Feast books before 2024 (9 from Heroes' Feast, 5 from Flavors of the Multiverse) keep their pictures. 5etools keeps these pictures in the image folder of the Deck of Many Morsels, a 2024 source.
- The Manage Homebrew and prerelease pages can save a 2024-edition brew, but the site does not load it.
- A 2014-edition brew can name a 2024 book in `_meta.dependencies` or `_meta.includes` for monsters, spells or classes. That brew makes the site show no brews in that browser. 5etools loads these data types one book at a time, and a stripped book is not there. To find the brew, look for `Could not find prerelease/brew URL for source` in the browser console. Then delete the brew that names that source.
- The changelog page names the 2024 books.

## Files

| File | Purpose |
| --- | --- |
| `fivetools.py`, `bin/fivetools` | The CLI. |
| `strip-2024.mjs` | The strip. It loads the site's own parser and renderer to classify sources and to read link tags. |
| `run-site-test.mjs` | Runs one upstream test from `test/`. |
| `smoke.py` | The browser check. It needs Playwright with Chromium. |
| `<root>/.fivetools-strip.json` | Marker: when the strip ran, on which upstream commit, what it removed, and the check results. |
| `<root>/.fivetools-brews.json` | Record of each brew that `brew add` installed. |
| `.cache/` | The homebrew repository index and the last strip reports. |
