# Headless end-to-end check (memory notifications)

`tools/e2e/run.py` proves, on a machine with GNOME Shell 50, without touching the desktop session, that:

1. Vitals loads in a real headless GNOME Shell with no JS errors attributed to it;
2. with custom thresholds a warning notification appears once and does not repeat while readings stay in
   the warning band, and a critical notification (critical urgency) replaces it once the critical threshold
   drops below current usage;
3. with the colour source, the thresholds come from `memory-colors`;
4. disabling the extension removes its notification source, it ends exactly `INACTIVE`, and the log stays clean.

```sh
python3 tools/e2e/run.py              # full run, prints a PASS/FAIL table, exit 0 only on full PASS
python3 tools/e2e/run.py --keep       # keep the work dir (logs, probe JSON) even after a PASS
python3 tools/e2e/run.py --self-test  # synthetic checks only (log scanner, attribution, rules)
python3 tools/e2e/run.py --scan-marker <token>   # marked processes and unit state for a run's token
```

Needs: Linux with unprivileged user namespaces, `bwrap`, a systemd user manager (`systemd-run --user`),
GNOME Shell 50 (`--headless`), `dbus-daemon`, `dbus-run-session`, `gsettings`, `gnome-extensions`,
`gdbus`, `glib-compile-schemas`, `msgfmt`, Python 3.9+. Memory usage must be between 3 % and 99 %.
A run takes about a minute.

Other flags: `--workdir PARENT` (where the fresh work dir is created, default the system temp dir),
`--source-dir DIR` (stage the extension from another tree, e.g. a mutant copy), `--runtime-max S`
(the unit's `RuntimeMaxSec`, default 300), `--deadline S` (driver deadline before forced teardown, default 240),
`--debug-hang session|pid1` (test mode for the teardown proofs below).

## What runs where

```
host:  run.py (driver, stdlib Python)
         └─ systemd-run --user --unit=vitals-e2e-<token> --collect --pipe --wait
              -p KillMode=control-group -p RuntimeMaxSec=300 -p TimeoutStopSec=5   (transient user service)
              └─ bwrap  (host-side monitor; unit main process)
                   └─ [new pid/ipc/net/uts/user namespaces] run.py --stage pid1   (namespace PID 1, --as-pid-1)
                        ├─ dbus-daemon --config-file=/work/system.conf          (private system bus, nothing activatable)
                        └─ dbus-run-session --config-file=/work/session.conf    (private session bus, dconf-service only)
                             └─ run.py --stage session: gsettings, gnome-shell --headless, gnome-extensions, steps a–f
```

- The **driver** checks the work-dir rules, hashes the real dconf db, runs the self-test, creates a fresh
  work dir, stages into it, launches the unit, watches it, and afterwards re-checks the evidence, scans the
  Shell log, re-hashes dconf and scans for leftover processes.
- **Staging** (host, into the work dir only): the release zip's file set from the checkout (or `--source-dir`)
  — everything but dotfiles, `README.md`, `AGENTS.md`, `howtouse.gif`, `tools/`, `*.po`, `<domain>.pot` and a
  stale `gschemas.compiled`, as in `.github/workflows/main.yml` — then `msgfmt` for each locale's `<domain>.po`
  and `glib-compile-schemas --strict`, into `data/gnome-shell/extensions/<uuid>/`; the probe extension next to it.
  Committed `.mo` files are not copied: every `<domain>.mo` that runs was compiled by the staging itself.
  The uuid, name, gettext domain and schema id are read from `metadata.json`, never hard-coded; the uuid and the
  domain must be single path components (no `/`, `.` or `..`). The source dir is opened once and walked by descriptor: each subdirectory is
  opened relative to its parent's fd with `O_DIRECTORY|O_NOFOLLOW` and each file read relative to its directory's
  fd with `O_NOFOLLOW`, so a directory swapped for a symlink mid-walk is refused, not followed. Symlinks and
  non-regular files are refused, and `msgfmt` gets each `.po` on stdin, so nothing outside the source tree (e.g.
  under the real home) can be copied into `/work`.
- **Sandbox**: `--clearenv` plus only the variables the driver sets; `/usr` and `/etc` read-only (with the
  merged-`/usr` symlinks), fresh `/proc` and `/dev`, tmpfs on `/tmp`, `/run`, `/var` and `/home`, the checkout
  read-only at `/src`, the work dir read-write at `/work`, `0700` dirs for `XDG_RUNTIME_DIR` and the bus
  sockets (`/run/e2e`). No `/sys`, no `/dev/dri` (the Shell runs a surfaceless renderer), no network
  (`--unshare-net` also hides abstract sockets). `HOME` and the XDG dirs point into `/work`.
- **PID 1** checks that `/work` holds exactly the staged layout, that `/run/dbus/system_bus_socket` and the
  real home are absent, writes `out/pid1.json`, starts the private system bus, runs the session stage under
  `dbus-run-session`, reaps, and exits with the session stage's code. Its exit kills the namespace.
- The **session stage** writes the settings (and reads them back), starts
  `gnome-shell --headless --wayland --no-x11 --virtual-monitor 1280x800` (log in `out/shell.log`), waits for
  `org.gnome.Shell` on the private bus, then for the probe's `ready`, and only then enables Vitals, so its first
  reading cannot come before the probe listens. It runs steps a–f and writes `out/results.json`.

## The probe

`probe/` is a throwaway extension (`vitals-e2e-probe@localhost`), staged only into the sandbox's data dir and
enabled first. It appends one JSON line per event to `$VITALS_E2E_PROBE_LOG`, each with `seq` (+1 per line),
monotonic `t_us`, the run marker and `ev`:

- `env`: the Shell's `DBUS_SYSTEM_BUS_ADDRESS` / `DBUS_SESSION_BUS_ADDRESS` and whether the host socket
  paths or the real home exist inside; then `ready` once its listeners are in place.
- `source-added` / `source-removed` and `notification-added` / `notification-removed` on every MessageTray
  source, with probe-assigned ids, source title, title, body, urgency, and the invocation id current when the
  Shell emitted them (50.6 emits `notification-added` synchronously inside the notifier's call).
- It wraps `Main.panel.addToStatusArea` (restored in `disable()`); when the Vitals button is added it wraps, on
  that live instance only, `_notifier.onReading` (`reading-start` with the invocation id, the raw 0–1 value and
  the settings its own `Gio.Settings` sees on the staged schema; `reading-done` after a normal return; `error`
  and rethrow), `_notifier._resetState` (`reset` with the settings read just before and just after it), and
  `_values.returnIfDifferent`, `_updateDisplay`, `_sensors._returnValue` (an `error` line and rethrow, because
  `sensors.js` swallows exceptions in its promise `catch`). No test hooks in the production code.

## Assertions

Settings attribution: a step's settings are in effect from the reset after the step's writes whose
before/after reads both equal the step's target (one reset per changed key). Only additions tagged with an
invocation that started after that point, observed exactly the target and ended in `reading-done` count for
the step. Probe output only counts once its `seq` is past the step's start.

| Step | Settings | Passes when |
|---|---|---|
| load | probe enabled at start | Vitals `ACTIVE` via `gnome-extensions info`, probe wrapped the button |
| a | custom, warning 1, critical 100 | a warning add, source titled with the metadata name, normal urgency |
| b | same | over ≥ 5 s, ≥ 3 qualifying `reading-done` with raw in [0.01, 1.0) after it, exactly one add since enabling |
| c | critical 2 | a critical add (urgency 3, raw ≥ 0.02); the warning's `notification-removed` carries the same qualifying invocation and comes before it |
| d1 | critical 100, `memory-colors` `['0 0 1 0','2 1 1 0','3 1 0 0']`, still custom | a warning add with `warning at 1%`, then ≥ 2 more readings, no critical |
| d2 | `memory-notify-source 0` | a critical add with `critical at 3%`, raw in [0.03, 1.0): only the colour bands can make it critical |
| e | `gnome-extensions disable` | a fresh Vitals `source-removed`, no active Vitals source, state exactly `INACTIVE` in 15 s, no reading after |
| f | — | the Shell process is alive at every step and at teardown |

Whole-log rules: no `error` line; every line has an integer `seq` and a string `ev`, `seq` is contiguous and
every line carries this run's marker; no partial or unparsable line at the end; every Vitals add carries an
invocation that logged `reading-done`; at most one Vitals notification active at any time; no critical add from
an invocation that observed custom thresholds with critical 100. The Shell log scan groups an error headline
(`JS ERROR`, `Exception`, `TypeError`, `ReferenceError`, any GLib `-CRITICAL **:` such as `Gjs-CRITICAL` or the
Shell's `console.error` output) with the stack lines that follow — GJS `name@file:line` frames, the Shell's
blank line + `Stack trace:` + indented frames, and `== Stack trace for context ==` dumps — and flags it when the
headline or any frame names the Vitals or probe uuid (GJS names the file only in the stack for async errors), or
the headline starts with `<name>: `.

## Teardown and lifetime

- The unit is the sandbox's lifetime. Normal end: the session stage stops the Shell through its own `Popen`
  handle (SIGTERM, 10 s, SIGKILL) — after a best-effort `gnome-extensions disable` if a step failed before e, so
  Vitals' timers don't run into the Shell's shutdown and bury the real failure in the log — and exits; PID 1 exits with its code; the kernel kills what is left in the
  namespace; bwrap exits; the unit finishes and `--collect` removes it.
- Forced teardown (deadline, driver error, Ctrl-C, SIGTERM/SIGHUP to the driver):
  `systemctl --user kill --signal=SIGKILL vitals-e2e-<token>.service` — the kernel delivers it to every
  process in the unit's cgroup, whatever state bwrap's monitor or PID 1 is in — repeated every 0.3 s until the
  launcher (`systemd-run`) has exited **and** `systemctl --user is-active` says `inactive` or `unknown`, bounded
  at 30 s; past the bound the row reports cleanup as unconfirmed (FAIL) with the last error. A kill that lands
  before `systemd-run` has registered the unit fails ("not loaded") while the launcher can still start it, which
  is why an inactive state counts only once the launcher is done. The same kill also runs, without any forced
  reason, whenever the launcher has exited but the unit is still active (a transient unit outlives a launcher
  that died). Each `systemctl` call is limited to the time left and its errors (timeouts included) stay inside the
  loop, so the leftover scan and the report always run. This is the only thing the driver ever signals. `systemd-run` runs in its own session, so a terminal Ctrl-C reaches only the driver, and SIGINT,
  SIGTERM and SIGHUP are blocked around its `Popen`, so an interruption can't lose the launcher's handle.
- The run passes only when it ended without forced teardown **and** `systemd-run` exited 0 (the session
  stage's, PID 1's and bwrap's exit code; a `RuntimeMaxSec` stop is non-zero), on top of the evidence rows.
- If the driver dies (even SIGKILL), `RuntimeMaxSec` stops the unit (SIGTERM, then SIGKILL after
  `TimeoutStopSec=5`). `--die-with-parent` stays on bwrap but nothing relies on it.
- Leftover check after every run: the unit is `inactive`/`unknown` and no readable `/proc/*/environ` carries
  `VITALS_E2E_MARKER=<token>` (the marker is set on the unit, so bwrap's monitor carries it too). A mid-run scan
  must see a marked `gnome-shell`, so the final scan can't pass vacuously.

## Work dir

`--workdir` names a parent. The driver refuses a parent inside `~/.config`, `~/.local`, `$XDG_CONFIG_HOME`,
`$XDG_DATA_HOME`, the checkout or `--source-dir` (exit 2, nothing created), then creates a fresh `0700` child
with an atomic `mkdir` of a random name relative to a held fd on the parent, and holds the child open by fd too.
Only that child is staged, bound as `/work` and removed, after a full PASS without `--keep`. Removal checks that
the child's name still has the recorded dev/inode, deletes the contents through the held fd (entries examined with
`lstat` relative to their directory's fd, subdirectories opened `O_DIRECTORY|O_NOFOLLOW` and checked, links and
files unlinked), so renames in a shared parent can't redirect the recursive part; the then-empty entry is removed
by name only while that name still has the recorded identity (`rmdir` can only take an empty directory).
Otherwise the tree is retained and the run reports cleanup unconfirmed (exit 1). Anything else in the parent is
never visible in the sandbox and never deleted. On failure the child is kept and its `out/` holds
`sandbox.log`, `shell.log`, `probe.jsonl`, `pid1.json`, `results.json` and `host-results.json`.

Known limit, accepted for a single-user machine: some steps still use the child's name, not its held fd. These
are the moment between `mkdir` and opening the child, staging writes, the `/work` bind and the final `rmdir`.
Another process that can rename entries in the parent could swap the child at those moments. The guarantees above
about the recursive removal still hold, but these steps don't. The parent's mode isn't checked. The default is
Python's `tempfile.gettempdir()`, which honours `TMPDIR`. A sticky `/tmp` limits renames to your own processes,
the directory's owner and privileged processes. A `TMPDIR` pointing at a world-writable, non-sticky directory
limits nothing. On a shared host, pass a private parent you own: `--workdir "$XDG_RUNTIME_DIR"`. Check that the
variable is set first, because an empty value falls back to the default. A run with
`/run/user/1000` passed 25/25 on 2026-11-28.

Everything in `out/` after launch is untrusted (the extension under test ran with write access to it). The driver
opens `out/` once, before launch, and keeps that fd: evidence is read relative to it with `O_NOFOLLOW|O_NONBLOCK`
and must be a regular file (a link, FIFO or oversized file is a failed row, never followed); the host report is
created there exclusively under a random name and renamed into place. The unit and leftover rows are computed
before any evidence is parsed, and each evidence section turns malformed content into a failed row.

## What it never touches

- The user's session bus, system bus, dconf database, `~/.local/share/gnome-shell/extensions`, running Shell or
  settings: every `gsettings`, `gnome-extensions` and `gnome-shell` call runs inside the sandbox, against the
  private buses and `/work`. Before and after a run the driver records the sha256 and mtime of the real
  `~/.config/dconf/user` (read only) and fails if either changed. The live desktop can write that file at any
  moment (any app saving a setting), so a change alone doesn't prove a leak; a second row reads the file's bytes
  for the probe uuid, which the sandbox writes into its `enabled-extensions` and which GVDB stores verbatim. If
  only the hash row fails, the live session most likely wrote a setting during the run: check, then re-run.
- The one exception: creating, killing (only on forced teardown) and collecting the run's own transient user
  unit `vitals-e2e-<token>.service` in the user's systemd manager. It changes no settings; `--collect` removes it.
- No process the driver didn't start is ever signalled; the driver signals only its own unit, by name.
