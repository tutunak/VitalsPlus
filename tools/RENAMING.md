# The rename to Vitals Plus, and what is open before an extensions.gnome.org (EGO) submission

In identity, until this rename the fork differed from upstream only in `metadata.json` (uuid `vitals-fork@tutunak.github.io`,
name "Vitals (fork)", url `https://github.com/tutunak/Vitals`) and its GType names; it kept upstream's settings
schema, gettext domain, CSS classes and status-area role. The rename gave it an identity of its own, to be
published from `https://github.com/tutunak/VitalsPlus` and later on EGO.

## Names

| | Before | Now |
|---|---|---|
| Display name (`metadata.json` `name`) | Vitals (fork) | Vitals Plus |
| uuid | `vitals-fork@tutunak.github.io` | `vitals-plus@tutunak.github.io` |
| url | `https://github.com/tutunak/Vitals` | `https://github.com/tutunak/VitalsPlus` |
| Schema id | `org.gnome.shell.extensions.vitals` | `org.gnome.shell.extensions.vitals-plus` |
| Schema path | `/org/gnome/shell/extensions/vitals/` | `/org/gnome/shell/extensions/vitals-plus/` |
| Schema file | `schemas/org.gnome.shell.extensions.vitals.gschema.xml` | `schemas/org.gnome.shell.extensions.vitals-plus.gschema.xml` |
| gettext domain (metadata, schema XML) | `vitals` (schema XML: `gnome-shell-extensions`) | `vitals-plus` |
| Catalog files | `locale/vitals.pot`, `locale/*/LC_MESSAGES/vitals.po`, `vitals.mo` | `locale/vitals-plus.pot`, `…/vitals-plus.po`, `vitals-plus.mo` |
| GTypeNames | `VitalsFork{MenuButton,Sensors,Values,MenuItem}` | `VitalsPlus{MenuButton,Sensors,Values,MenuItem}` |
| Status-area role (`extension.js`) | `vitalsMenu` | `vitalsPlusMenu` |
| CSS classes (`stylesheet.css`, `extension.js`, `tools/icon-spacing.py`) | `vitals-*` | `vitals-plus-*` |
| Preferences class (`prefs.js`) | `VitalsPrefs` | `VitalsPlusPrefs` |

With a different schema id and path, gettext domain, GType names, role and CSS prefix, Vitals Plus and the original
can be installed side by side; the installer still selects only one of them (and never the previous uuid).

Why this name (checked 2026-11-28; re-check before submitting):
- EGO accepts fork names derived from the original in practice, e.g. system-monitor-next (pk 3010) and
  Top Bar Organizer Plus (pk 10350). For a fork, the reviewer asked for a schema id and path that differ from the
  original and a "fork of" line in the description, as in the review of Rounded Window Corners Reborn
  (https://extensions.gnome.org/review/55303).
- `https://extensions.gnome.org/extension-query/?search=vitals` returned 8 results. The only names containing "vital"
  were Vitals itself (`Vitals@CoreCoding.com`, https://extensions.gnome.org/extension/1460/vitals/) and an unrelated
  "vitals widget" (`vitalsWidget@ctrln3rd.github.com`, https://extensions.gnome.org/extension/9072/vitals-widget/).
- Known risks, accepted: a derived name can read as an official edition of Vitals. "Vitals Plus" is also the name of a
  clinical vital-signs monitor from Capsule, a different field. No trademark registry has been searched (below).

## Other changes in the rename

- `metadata.json`: description keeps upstream's text about what the code does, adds the memory-usage notifications,
  points feature requests and bugs at `github.com/tutunak/VitalsPlus/issues` and ends with "A fork of Vitals by
  corecoding." The `donations` block (upstream author's PayPal) is gone. `version` and `shell-version` are unchanged.
- Public IP: the default of `network-public-ip-provider` is `2` (api.ipify.org) instead of `0` ("Core Coding",
  `https://ipv4.corecoding.com`, the upstream author's server). Later the "Core Coding" provider was removed
  altogether (see "Authorship, licence and the Core Coding removal" below).
- `prefs.ui` About text: issues link to this fork, "Based on Vitals by corecoding" links upstream, no Donate link.
  The preferences sidebar title is the extension's `name` from `metadata.json`, set at runtime in `prefs.js`.
  Reworded afterwards (below).
- Donations: `.github/FUNDING.yml` deleted, donate line dropped from `README.md`.
- `.github/ISSUE_TEMPLATE/`: the contact link and the checkboxes point at this fork's README, not upstream's wiki.
- Release workflow (`.github/workflows/main.yml`): runs only by hand (`workflow_dispatch`); pushing to `master`
  creates no release. It compiles `vitals-plus.po` and builds, lints (`shexli`) and uploads `vitals-plus.zip`.
  Tags still derive from `metadata.json` `version`.
- `tools/e2e/run.py` reads the gettext domain from `metadata.json` and compiles every `<domain>.mo` itself; committed
  `.mo` files are not staged.
- `LICENSE` is unchanged. The copyright headers in `values.js` and `sensors.js` ("Chris Monahan") keep their text and
  terms; a line for the fork's author was added under them (below).

### Authorship, licence and the Core Coding removal

The owner decided on 2026-11-28 to drop mentions of the previous author that nothing requires, and to be named as an
author. What stays is what the licence, the EGO attribution rule or the installer's migration needs.

- About text (`prefs.ui`): "Vitals Plus by Dmitrii Kotov (tutunak), based on Vitals by corecoding. Feature requests or
  bugs? Please visit GitHub. No warranty, expressed or implied." The msgid changed by hand in the `.pot` and in every
  `.po`; the entry is plainly untranslated there now (no `#, fuzzy`, no `#|`, no old translation, which carried the
  original author's donate links). The `.pot` header's `Last-Translator` is the placeholder
  `FULL NAME <EMAIL@ADDRESS>`. Translator credits in the `.po` headers (es, pl, tr) are kept.
- Copyright: `// SPDX-License-Identifier: GPL-2.0-or-later` and `// Copyright (c) 2026 Dmitrii Kotov (tutunak)` start
  `notifier.js` and `helpers/notify.js`, the fork's own files. `sensors.js` and `values.js` get
  `Copyright (c) 2026, Dmitrii Kotov (tutunak)` under Chris Monahan's line. Upstream files without a header got none.
- `README.md`: a byline ("By Dmitrii Kotov (tutunak), based on Vitals by corecoding."), a "License" section, the
  "This fork" section trimmed (no upstream issue link, no Core Coding sentence), "Credits" cut to one sentence (Vitals,
  and freon as its origin), the Disclaimer names the authors of Vitals Plus only.
- Core Coding provider removed. `network-public-ip-provider` is `1` = MyIP.com, `2` = ipify (default); a stored `0` or
  any unknown value is treated as ipify, so the schema has no `<range>` (the installer tests migrate a stored `0`
  from the original). `sensors.js` has no `https://ipv4.corecoding.com` branch. In prefs the combo lists MyIP.com
  (row 0) and ipify (row 1), row `i` is value `i + 1`, and a stored `0` or unknown value shows as ipify without
  being written back. Only MyIP.com gives a country flag. A lookup that is not the latest one started, or whose
  provider is no longer the selected one, reports nothing (a slow MyIP.com answer after a switch to ipify used to
  install its flag, and the ipify answer with the same address was then dropped as unchanged).

### Translations

The catalogs were edited by hand, not regenerated: the `.pot` was made with Poedit and the extra keyword
`_returnValue:2`, some live msgids are only translated dynamically (e.g. `'Average'` in `values.js`), so plain
`xgettext` drops them; and the `.po` files are out of sync with the `.pot`, so `msgmerge` against it drops live
translations (tried: Czech 182 → 173 translated). After the `git mv`s only the schema file name in `#:` references and
`X-Poedit-SearchPath-5`, and the About msgid, changed. The About entry is `#, fuzzy` in every `.po`, with the old
msgid as `#|` and the old translation kept as a hint; the committed `.mo` files were recompiled with `msgfmt`. Every
locale lost exactly that one translated message to fuzzy; no other msgid left the translated set. That entry was
later reworded and made plainly untranslated (below).

## Moving an existing install (the owner's laptop)

`tools/install.sh` knows the previous uuid (`PREVIOUS_UUID`/`PREVIOUS_URL`, next to `ORIGINAL_UUID`). From a checkout
of this tree:

    tools/install.sh --migrate-settings

- It refuses, changing nothing, if a copy under the previous uuid (user or system extensions dir) carries another url.
  The same check runs again right before the selection changes; a refusal there leaves the selection unchanged, but
  the published bundle and any copied settings stay, and the message says so.
- It publishes Vitals Plus, copies the settings from `/org/gnome/shell/extensions/vitals/` (used by the original and
  the previous uuid) to the new path if the new path is still empty, verifies the copy from a separate process, then
  in one transaction selects Vitals Plus and deselects the original and the previous uuid, and verifies that from a
  separate process too. A failed or unverified copy stops before the selection changes; a selection that fails its check exits non-zero. Details: `--help`.
- `tools/install.sh --restore-original` selects the original and deselects both Vitals Plus and the previous uuid
  (the previous uuid and the original register the same status-area role, `vitalsMenu`).
- The script never deletes the old fork's folder. Once Vitals Plus works, delete
  `~/.local/share/gnome-shell/extensions/vitals-fork@tutunak.github.io` by hand if you like.
- The install tests (`bash tools/tests/install/run.sh`) cover the migration, the previous uuid and the failure cases
  in a throwaway keyfile settings backend.

## Still open before an EGO submission

- [x] **Trademark**: the owner accepted the name on 2026-11-28; no registry search (USPTO, EUIPO, WIPO) was done.
- [ ] **Licence**: EGO wants GPL-2.0-or-later-compatible terms and credit to the original author.
  - [x] The fork's own code is GPL-2.0-or-later (owner's decision, 2026-11-28): SPDX and copyright lines in the new
        files, a copyright line next to upstream's in `sensors.js` and `values.js`, a "License" section in `README.md`.
  - [ ] The inherited code: `LICENSE` is the GPL-2.0 text, and upstream's README does not say whether "or later"
        applies. The audit task decides it; until then keep upstream's headers and `LICENSE` as they are.
- [ ] **`shell-version`**: `["45" … "51"]`. EGO allows stable releases plus at most one development release and no
      future versions: check that 51 is released (or the current development release) on the submission day, and
      test on the versions listed.
- [ ] **`shexli`** on the release zip: run the workflow by hand, or locally `pip install shexli "tree-sitter<0.26"`
      and `shexli vitals-plus.zip`. Upload the workflow's zip (no `gschemas.compiled`, `.po`, `.pot` or `tools/`),
      not `tools/install.sh --pack-only` output, which includes `gschemas.compiled` for local installs.
- [ ] **Screenshots** for the EGO page (the README's `howtouse.gif` is upstream's demo).
- [ ] **"Not AI-generated" review**: EGO rejects submissions that look machine-generated (unnecessary code,
      inconsistent style, imaginary APIs, prompts in comments). The submitter must be able to explain every line
      uploaded, including code written with AI help; review and trim before submitting.
- [ ] The About text is untranslated in every locale until translators update it.

Review guidelines: <https://gjs.guide/extensions/review-guidelines/review-guidelines.html>. Re-check for each
submission: everything created in `enable()` is undone in `disable()`; no GTK in the Shell process and no St/Clutter in
prefs; low log volume; `nvidia-smi` is spawned carefully (`helpers/subprocess.js`); the public IP lookup stays a
user-visible, switchable feature (`include-public-ip`), not telemetry; every file under `icons/` is referenced.
