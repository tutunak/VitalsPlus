# Renaming the fork and publishing it on extensions.gnome.org (EGO)

Checklist for the future rename. Today the fork differs from upstream only in `metadata.json`
(`uuid` `vitals-fork@tutunak.github.io`, name `Vitals (fork)`, `url`); everything else still carries
upstream's identity on purpose, so the user's Vitals settings carry over (`tools/install.sh`).

`file:line` references come from `grep -rnI -E 'corecoding|CoreCoding|Vitals|vitals' --exclude-dir=.git --exclude-dir=icons .`
run on commit `6803448` plus this change. **Line numbers drift** (the memory-notification work edits
`extension.js`, `prefs.js`, `prefs.ui`, the schema): re-run the grep before each step.

Do the rename in one commit, install it with `tools/install.sh`, and check `journalctl -f -o cat /usr/bin/gnome-shell`.

## Order of operations when the old fork is already installed

`install.sh` reads the fork's uuid from the tree, and it only ever deselects the original (`Vitals@CoreCoding.com`)
and the uuid in the tree. After a rename with GTypes and panel role made unique, an old fork that stays
selected would load next to the renamed one: two indicators, two sets of notifications.

- [ ] **Before** changing `metadata.json`, with the tree still on the old uuid: `tools/install.sh --restore-original`. That deselects the old fork uuid (and reselects the original).
- [ ] Rename, then `tools/install.sh`: it selects the new uuid and deselects the original.
- [ ] After the new copy works: delete the old fork's folder by hand (`~/.local/share/gnome-shell/extensions/vitals-fork@tutunak.github.io`); the script never deletes it. Optionally remove the old uuid from `disabled-extensions` (Extensions app).
- [ ] If the old uuid is still selected after the rename (the order above was skipped): `gnome-extensions disable vitals-fork@tutunak.github.io`, or edit `enabled-extensions` in the Extensions app / dconf editor. Running `--restore-original` after the rename does not help: it deselects the new uuid.

## 0. Decide the names first

Planned (decided 2026-11-28; rename only if upstream declines corecoding/Vitals#617):

| | |
|---|---|
| Display name | Vitals Plus |
| uuid | `vitals-plus@tutunak.github.io` |
| Schema id and path | `org.gnome.shell.extensions.vitals-plus`, `/org/gnome/shell/extensions/vitals-plus/` |
| gettext domain | `vitals-plus` |

Why and what was checked (2026-11-28, before publishing re-check all of it):
- EGO accepts fork names derived from the original in practice, e.g. system-monitor-next (pk 3010) and
  Top Bar Organizer Plus (pk 10350). For a fork, the reviewer asked for a schema id and path that differ from the
  original and a "fork of" line in the description, as in the review of Rounded Window Corners Reborn
  (https://extensions.gnome.org/review/55303).
- On 2026-11-28, `https://extensions.gnome.org/extension-query/?search=vitals` returned 8 results. The only names
  containing "vital" were Vitals itself (`Vitals@CoreCoding.com`, https://extensions.gnome.org/extension/1460/vitals/)
  and an unrelated "vitals widget" (`vitalsWidget@ctrln3rd.github.com`,
  https://extensions.gnome.org/extension/9072/vitals-widget/).
- Known risks, accepted: a derived name can read as an official edition of Vitals. "Vitals Plus" is also the
  name of a clinical vital-signs monitor from Capsule, a different field. No trademark registry was searched
  directly. Search USPTO, EUIPO and WIPO before publishing.
- Put "A fork of Vitals by corecoding" in the description and the README.

- [ ] New display name, unique on EGO (the guidelines require a fork to have a name that distinguishes it; "Vitals (fork)" is a placeholder).
- [ ] New uuid `extension-id@namespace`: only letters, digits, `.`, `_`, `-`; namespace not `gnome.org`; `username.github.io` is fine.
- [ ] New schema id `org.gnome.shell.extensions.<new-id>` and path `/org/gnome/shell/extensions/<new-id>/` (EGO requires both prefixes), different from `org.gnome.shell.extensions.vitals`.
- [ ] New gettext domain (suggest the new id).
- [ ] Unique GType names, status-area role and (optionally) CSS prefix.

## 1. Identity places

| Place | `file:line` | Change |
|---|---|---|
| uuid | `metadata.json:10` | new uuid. The install dir name must equal it. `tools/install.sh` reads it from here, nothing else hard-codes it except `AGENTS.md:5,9,51` and the `README.md` "This fork" section |
| name | `metadata.json:4` | new unique name |
| url | `metadata.json:9` | the fork's repo. `tools/install.sh` identifies "this fork" by uuid **and** url, so change both in the same commit and re-run it; an old install with the old url will be refused (remove it by hand) |
| version | `metadata.json:11` | leave: EGO owns it (`AGENTS.md`) |
| description | `metadata.json:2` | still upstream's text, "please use GitHub" refers to upstream; reword |
| shell-version | `metadata.json:6-8` | EGO: stable releases plus at most one development release, no future versions. Check `51` is released before submitting |
| settings schema id | `metadata.json:5`, `schemas/org.gnome.shell.extensions.vitals.gschema.xml:3` | new id (see §2) |
| schema path | `schemas/org.gnome.shell.extensions.vitals.gschema.xml:3` | new path (see §2) |
| schema file name | `schemas/org.gnome.shell.extensions.vitals.gschema.xml`, `.gitattributes:18` | must be `<schema-id>.gschema.xml` (EGO); rename with `git mv` and fix `.gitattributes:18` |
| schema gettext domain | `schemas/…gschema.xml:2` (`gnome-shell-extensions`) | set to the new domain so schema strings translate with the extension's catalogs |
| gettext domain | `metadata.json:3` | new domain. Code already reads it from metadata (`prefs.js:31`; `extension.js:14` uses the Extension API's `_`) |
| `.po`/`.mo`/`.pot` names | `locale/*/LC_MESSAGES/vitals.po`, `vitals.mo`, `locale/vitals.pot` | rename to `<domain>.po/.mo/.pot` (`git mv`); `tools/install.sh` already uses the domain from `metadata.json` |
| `.po`/`.pot` references | `locale/vitals.pot:24,48,…`, `locale/*/LC_MESSAGES/vitals.po:21,45,…` (`org.gnome.shell.extensions.vitals.gschema.xml:N` source comments) | regenerate: `xgettext`/Poedit for the `.pot`, then `msgmerge -U` each `.po` |
| status-area role | `extension.js:678` (`'vitalsMenu'`) | unique string; `addToStatusArea` throws if the role is taken |
| GTypeName `VitalsMenuButton` | `extension.js:23` (class `extension.js:22`) | unique name; a clash makes `registerClass` fail if the original is loaded in the same Shell |
| GTypeName `Sensors` | `sensors.js:42` | same; the name is generic, prefix it |
| GTypeName `Values` | `values.js:45` | same |
| `MenuItem` (no GTypeName) | `menuItem.js:6` | GJS generates `Gjs_MenuItem`; add an explicit prefixed `GTypeName` so it cannot collide |
| CSS classes `vitals-*` | `stylesheet.css:1-35`, `extension.js:55,121,125,203,259,274,481`, generator `tools/icon-spacing.py:64,79` | optional rename, needed only if both copies can ever run together: the Shell loads every extension's stylesheet into one theme, so equal class names share rules. Rename in all three places together |
| preferences class | `prefs.js:847` (`VitalsPrefs`) | cosmetic, separate process; rename for consistency |
| module-level `vitalsMenu` | `extension.js:20,676-683` | cosmetic |

## 2. Settings: new schema id and path, and carrying the user's settings over

Why change them: with two schemas on the same dconf path (or the same id) the original and the renamed
extension write the same keys, and an EGO-installed original with the same id would clash.

How the values are found: `Extension.getSettings()` (`extension.js:29`, `prefs.js:27,849`) loads the
schema from the extension's own `schemas/` dir; dconf stores values under the schema's *path*. A new path
means empty settings. Verified for the current fork: a different uuid with the same id and path reads
the same values.

Options to carry them over:

1. **One-time `dconf dump /org/gnome/shell/extensions/vitals/ | dconf load /org/gnome/shell/extensions/<new-id>/`
   in `tools/install.sh` (recommended).** No runtime code in the Shell process, no second schema shipped,
   nothing for EGO reviewers to read, and it targets exactly the people who need it: the fork's current
   user. EGO users of the renamed extension have nothing to migrate. Guard it: run only when
   `dconf list /org/gnome/shell/extensions/<new-id>/` is empty, only with an explicit flag or prompt (it
   writes the live session's settings), and never write back to the old path. Keys that exist only in the
   new schema keep their defaults.
2. A first-run copy in extension code: needs a `Gio.Settings` on the *old* schema, so the old schema XML
   must ship inside the extension (a second schema to compile and review), runs in the Shell process
   forever, and looks like interfering with another extension's data. Not recommended.

Checklist:

- [ ] `schemas/…gschema.xml:3` id and path; rename the file; `metadata.json:5`.
- [ ] Add the migration step to `tools/install.sh` (option 1).
- [ ] Docs that name the old path: `README.md` development table (`dconf read/write /org/gnome/shell/extensions/vitals/hot-sensors`, `README.md` "Development Commands" table).
- [ ] The schema-key strings in `locale/*` change only through the `.pot`/`.po` regeneration above.

## 3. Upstream author's endpoints and links

- [ ] `sensors.js:95`: `https://ipv4.corecoding.com`, the default public-IP provider (schema key `network-public-ip-provider`, default `0` = "Core Coding", `schemas/…gschema.xml:93-97`; label `prefs.ui:829`). The fork would send every user's IP lookups to the upstream author's server and depend on it. Change the default to a provider you choose (`api.ipify.org` is `sensors.js:93`, provider `2`) or run your own, update the schema default/description and `prefs.ui:829`. EGO forbids telemetry; document the lookup in the description if it stays.
- [ ] `metadata.json:12-14`: `donations.paypal: "corecoding"` is the upstream author's. Replace with your own keys or drop the block (EGO: drop unused keys). Same for `README.md:145`, `.github/FUNDING.yml:12`, and the Donate link inside `prefs.ui:546`.
- [ ] `prefs.ui:546`: About text links to `github.com/corecoding/Vitals/issues` and `corecoding.com/donate.php`. Changing it changes the msgid: update `locale/vitals.pot:133` and run `msgmerge` so translations are not silently dropped.
- [ ] `README.md:26`: the demo gif is hot-linked from `raw.githubusercontent.com/corecoding/Vitals/main/howtouse.gif`. Host your own or drop it. The rest of `README.md` still describes upstream (`README.md:89,94,98` remove/clone/compile with the original's uuid and URL, `:136` prefs command).
- [ ] `.github/ISSUE_TEMPLATE/config.yml:4` (upstream wiki link) and the "Wiki" wording in `.github/ISSUE_TEMPLATE/bug_report.yml:2,11,13` and `feature_request.yml:2,11,13`.
- [ ] `.github/FUNDING.yml:12`.

## 4. Release workflow and lint

`.github/workflows/main.yml` (unchanged so far):

- [ ] `:21-27` msgfmt loop hard-codes `vitals.po`/`vitals.mo`; use the new domain.
- [ ] `:40` zip name `vitals.zip` and its `-x` list; `:46` `shexli vitals.zip`; `:89-90` asset path/name. Rename to the new id. The `-x` list already excludes `README.md`, `AGENTS.md`, `tools/*`, `*.po`, `*.pot`, `howtouse.gif` and `schemas/gschemas.compiled`, which is what EGO wants (no install scripts, no `.po`/`.pot`, schemas compiled by EGO): upload that zip, not the output of `tools/install.sh --pack-only` (that one includes `gschemas.compiled` for local installs).
- [ ] `:3-7` the workflow runs on **every push to `main`** and creates a release each time; check that is what the fork wants before pushing.
- [ ] `:49-58` tags are derived from `metadata.json` `version`, which EGO owns.
- [ ] Run `shexli` locally on the zip (`pip install shexli "tree-sitter<0.26"`) before each submission.

## 5. Licence and copyright: keep

- [ ] Keep `LICENSE` (GPL-2.0 text) and the BSD-style copyright headers (`values.js:1-`, `sensors.js:1-`, "Chris Monahan"). Redistribution must retain them. Add the fork's copyright line next to them for new files; do not replace upstream's.
- [ ] EGO requires the extension to be distributed under GPL-2.0-or-later-compatible terms and to credit the original author when it contains another extension's code. Check upstream's licence grant ("or later"?) before submitting; it is not stated in the repo README.
- [ ] Credit upstream (corecoding/Vitals) in the description or README.

## 6. What EGO checks

Review guidelines: <https://gjs.guide/extensions/review-guidelines/review-guidelines.html>. Points that apply here:

- [ ] **metadata.json well-formed**: unique `name` for a fork, uuid charset, no future `shell-version`, `url` to the repo, no unused keys (`donations`, `session-modes`).
- [ ] **GSettings schemas**: id base `org.gnome.shell.extensions`, path base `/org/gnome/shell/extensions`, XML in the zip, file name `<schema-id>.gschema.xml` (§1, §2).
- [ ] **Lifecycle**: no objects, signals or sources before `enable()`; everything undone in `disable()` (the usual rejection reason; `AGENTS.md`). Re-check any new code (memory notifications: timers, signal connections, notification sources).
- [ ] **No GTK in the Shell process and no St/Clutter in prefs**; shared helpers import neither side (`AGENTS.md`).
- [ ] **No excessive logging**, no deprecated modules (`Mainloop`, `ByteArray`), no `run_dispose`.
- [ ] **Scripts and binaries**: `nvidia-smi` is spawned (`sensors.js:62-64,635-647` via `helpers/subprocess.js:6`): spawn carefully and exit cleanly; no bundled binaries.
- [ ] **Telemetry**: the public-IP lookup (§3) must be a user-visible feature, not tracking.
- [ ] **Unnecessary files**: no install/build scripts (`tools/` is excluded by the workflow), no `.po`/`.pot`, no unused icons or images: check that everything under `icons/` is referenced (`extension.js:508,514`, `prefs.js:135-136`).
- [ ] **Copyright/trademarks**: no upstream logos or brand claims beyond attribution; "Vitals" itself is upstream's name, hence the unique-name rule.
- [ ] **Not AI-generated**: EGO rejects submissions that look machine-generated (unnecessary code, inconsistent style, imaginary API usage, LLM prompts in comments). The submitter must be able to explain and justify every line they upload, including code written with AI help. Review and trim new code before submitting.
- [ ] **Code of Conduct / political content**: name, description, screenshots.
- [ ] Extension must be functional; test on the Shell versions listed in `shell-version`.
