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
        applies. Audit of 2026-11-28: no upstream file says "or later" (`git grep` at `6803448`), GitHub reports
        upstream's licence as GPL-2.0, `sensors.js` and `values.js` carry a BSD-3-Clause notice. GPL-2.0-only,
        GPL-2.0-or-later and BSD are all compatible with GNOME Shell's GPL-2.0-or-later, and upstream ships on EGO
        under the same terms, so EGO's licensing rule is met either way. Whether "or later" applies to upstream's
        code only upstream can say; until then keep upstream's headers and `LICENSE` as they are.
  - [ ] Icon artwork: the zip now ships `icons/CREDITS` (the README's icon credits with the licences found
        upstream: Pop!_OS icon theme CC BY-SA 4.0, Adwaita LGPL-3.0 or CC BY-SA 3.0, Icon Development Kit CC0,
        Freon GPL-2.0) next to `icons/flags/flag-icons.LICENSE` (MIT). The three modified Freon icons
        (`original/fan`, `original/voltage`, `gnome/fan`) carry GPL-2.0 §2(a) change notices with dates from
        `git log --follow`, as an XML comment after the `<svg>` tag; whoever changes one of them adds the date. Still open: the terms of the iconfinder
        icons (`original/` temperature, cpu, memory, network) and daudix's icons are not recorded in the repo;
        `original/battery`, `original/gpu` and `gnome/gpu` have no credit at all; CC BY-SA 4.0 is not
        GPL-2.0-compatible for code (artwork is commonly accepted, but EGO has not been asked).
- [ ] **`shell-version`**: `["45" … "51"]`, all stable (gnome-shell tag `51.0` is dated 2026-09-14). Checked on
      2026-11-28: the headless e2e check (`tools/e2e/run.py`) passes on Shell 50.6, the notification code was read
      against `js/ui/messageTray.js` at 45.0, 46.0 and 51.0. 45, 46, 47, 48, 49 and 51 were not run. Test those
      before submitting, or narrow the list (an owner decision).
- [x] **`shexli`** on the release zip (shexli 0.2.1, 2026-11-28): one finding, EGO-M-004 on `shell-version`. It is
      shexli's own limit, not a metadata error: 0.2.1 treats every major version above 50 as a future release
      (`shexli/analyzer/rules/metadata.py`, `if major > 50`), and 51 is released. Nothing else reported. Upload the
      workflow's zip (no `gschemas.compiled`, `.po`, `.pot` or `tools/`), not `tools/install.sh --pack-only`
      output, which includes `gschemas.compiled` for local installs.
- [ ] **Screenshots** for the EGO page (the README's `howtouse.gif` is upstream's demo).
- [x] **"Not AI-generated" review** (2026-11-28): the fork's shipped changes since `6803448` were read for
      unnecessary code, comments that narrate or instruct, style that differs from upstream and APIs missing in
      Shell 45-51. Trimmed: two one-line format helpers in `helpers/notify.js`, the unused `settingsKeys` hook in
      `notifier.js`, the token object in `sensors.js` `_queryMemory` (a boolean does the same). The MessageTray
      calls in `notifier.js` match gnome-shell 45.0, 46.0 and 51.0. The submitter must still be able to explain
      every line uploaded.
- [ ] The About text is untranslated in every locale until translators update it.

## Submitting

1. Build the zip with the workflow (Actions, "Build Release Asset", "Run workflow"), or by hand from a clean checkout
   of `master`: compile each `locale/*/LC_MESSAGES/vitals-plus.po` with `msgfmt` as the workflow does, then run the
   workflow's `zip vitals-plus.zip -r * -x …` command.
2. Run `shexli vitals-plus.zip` (`pip install shexli "tree-sitter<0.26"`). Only the EGO-M-004 note above is expected.
3. Log in at <https://extensions.gnome.org/upload/> and upload `vitals-plus.zip`.
4. The screenshot for the EGO page is the owner's step (above).

Review guidelines: <https://gjs.guide/extensions/review-guidelines/review-guidelines.html>. Re-check for each
submission: everything created in `enable()` is undone in `disable()`; no GTK in the Shell process and no St/Clutter in
prefs; low log volume; `nvidia-smi` is spawned carefully (`helpers/subprocess.js`); the public IP lookup stays a
user-visible, switchable feature (`include-public-ip`), not telemetry; every file under `icons/` is referenced.
