#!/usr/bin/env bash
# Install this fork of Vitals in place of the original, or switch back.
# See `tools/install.sh --help`. Background: tools/RENAMING.md.
set -euo pipefail

# The extension this fork replaces. Never written to, uninstalled or deleted by this script.
ORIGINAL_UUID='Vitals@CoreCoding.com'

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
SCRIPT=$(basename "${BASH_SOURCE[0]}")
# Command substitution drops trailing newlines: make sure ROOT really is this script's checkout.
[[ $ROOT/tools/$SCRIPT -ef ${BASH_SOURCE[0]} ]] || { echo "error: cannot resolve the checkout of ${BASH_SOURCE[0]}" >&2; exit 1; }

EXT_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions"
DRY_RUN=0
PACK_ONLY=''
RESTORE=0
TMPD=''
STAGE=''
STAGE_ID=''   # device:inode of the staging dir this run created (a rename keeps it)

usage() {
    cat <<EOF
Usage: tools/$SCRIPT [--extensions-dir DIR] [--dry-run]
       tools/$SCRIPT --restore-original [--extensions-dir DIR] [--dry-run]
       tools/$SCRIPT --pack-only DIR
       tools/$SCRIPT --help

Install this fork (uuid and url from ./metadata.json) and select it in place of the
original Vitals ($ORIGINAL_UUID). The original stays installed, untouched, but is
deselected, so you can switch back with --restore-original.

Install:
  1. Builds a zip from the working tree: the release workflow's file set (no README.md,
     AGENTS.md, howtouse.gif, tools/, *.po, *.pot), .mo files compiled from the .po files,
     and schemas/gschemas.compiled (the release workflow leaves that one out).
  2. Refuses, before changing anything, if the uuid is empty, not name@namespace, equals the
     original's, or if the extensions dir (or a system extensions dir) already holds a
     different extension under the fork's uuid (same uuid AND same url = this fork).
     Also refuses if org.gnome.shell allow-extension-installation is off (the Shell then ignores
     the user extensions dir, so the fork would never load).
  3. Unpacks into a staging dir inside the extensions dir, validates it, then publishes with
     one rename: mv --exchange when an older copy of the fork exists, else a no-replace
     rename (renameat2 RENAME_NOREPLACE), which fails if anything appeared at the target in
     the meantime. After an exchange the displaced copy is checked again (uuid and url) and
     deleted only if it is this fork; otherwise it is exchanged back (or, if that fails, left
     where it is and named) and nothing else changes. No 'gnome-extensions install --force':
     it deletes the existing folder first.
  4. Switches the selection in ONE gsettings transaction on org.gnome.shell: the fork is
     added to enabled-extensions and removed from disabled-extensions, the original the
     other way round. Other uuids keep their order. The result is read back and checked.

The switch is pending until a fresh Shell: the Shell discovers extensions installed to disk
(as this script does) only at startup, and reloads code it already loaded only in a new
process. The running Shell turns the original off at once; the fork appears after you log
out and back in (Wayland) or press Alt+F2, r (X11).

A staging dir left behind by a killed run (.<uuid>.stage.*) is reported but never deleted
automatically; this script deletes only the staging dir it created itself.

Options:
  --extensions-dir DIR   extensions dir to use (default: ~/.local/share/gnome-shell/extensions)
  --dry-run              print every command that changes something instead of running it
                         (the zip is still built, in a temp dir; settings are only read)
  --pack-only DIR        only build DIR/<uuid>.shell-extension.zip, change nothing else
  --restore-original     first check that the original is installed and loadable (the copy the
                         Shell would load: user dir first, a system dir only if there is no
                         user copy; metadata, extension.js, Shell version, settings schema),
                         then select it and deselect the fork in one transaction. Deletes nothing.
                         Every copy under the fork's uuid (user and system dirs) must be this fork.
                         The original's settings-schema must be a compiled schema with a fixed path
                         in its own schemas/ dir.
  -h, --help             this text

Install and restore take one lock (flock on \$XDG_RUNTIME_DIR/vitals-fork-install.lock).

Caveat: dconf has no compare-and-swap. The read-back checks what was committed, but it
cannot detect an edit made by another app (e.g. Extensions) between the script's read of
the two lists and its apply; the stale lists would overwrite that edit. Do not toggle other
extensions while this script runs.

Refuses to run as root, and refuses an extensions dir (or a resolved system extensions dir)
whose path contains a newline. Needs: zip unzip msgfmt glib-compile-schemas gsettings gjs python3 flock.
EOF
}

die() { printf 'error: %s\n' "$*" >&2; exit 1; }
info() { printf '%s\n' "$*"; }

# Run a command that changes something, or only print it with --dry-run.
run() {
    if ((DRY_RUN)); then
        printf '+'
        printf ' %q' "$@"
        printf '\n'
    else
        "$@"
    fi
}

cleanup() {
    local rc=$?
    # Delete STAGE only while it still is the dir this run staged. After an exchange it holds whatever was at
    # the target, which is kept for the user to check (it may be someone else's extension).
    if [[ -n $STAGE ]] && [[ -e $STAGE || -L $STAGE ]]; then
        if is_staged_copy "$STAGE"; then
            rm -rf -- "$STAGE"
        else
            printf 'note: kept %s: it is not the copy this run staged (it came from the target); check it by hand\n' "$STAGE" >&2
        fi
    fi
    if [[ -n $TMPD && -d $TMPD ]]; then rm -rf -- "$TMPD"; fi
    exit "$rc"
}
# is_staged_copy PATH: PATH is the very dir this run staged (not a symlink, same device and inode)
is_staged_copy() { [[ -n $STAGE_ID && ! -L $1 && -d $1 && $(stat -c '%d:%i' -- "$1") == "$STAGE_ID" ]]; }
trap cleanup EXIT

# --- JSON helper (stdlib python) ------------------------------------------------------------
PY=$(cat <<'PYEOF'
import json, sys

def no_constant(name):
    # GJS JSON.parse (what the Shell uses) rejects these; Python accepts them by default.
    raise ValueError('%s is not valid JSON' % name)

def load(path):
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f, parse_constant=no_constant)
    except (OSError, ValueError) as e:
        sys.stderr.write('%s: %s\n' % (path, e))
        sys.exit(1)
    if not isinstance(data, dict):
        sys.stderr.write('%s: not a JSON object\n' % path)
        sys.exit(1)
    return data

cmd = sys.argv[1]
if cmd == 'get':                      # get FILE KEY -> string value, empty if not a string
    v = load(sys.argv[2]).get(sys.argv[3])
    if not isinstance(v, str):
        v = ''
    # Bash command substitution drops trailing newlines (and NULs), so a value with control characters
    # would reach the checks as a different string than the Shell sees: refuse such values.
    if any(ord(c) < 32 or ord(c) == 127 for c in v):
        sys.stderr.write('%s: "%s" contains a control character\n' % (sys.argv[2], sys.argv[3]))
        sys.exit(1)
    print(v)
elif cmd == 'same':                   # same FILE UUID URL -> exit 0 if both match and are non-empty
    m = load(sys.argv[2])
    ok = (isinstance(m.get('uuid'), str) and m.get('uuid') == sys.argv[3] and sys.argv[3] != ''
          and isinstance(m.get('url'), str) and m.get('url') == sys.argv[4] and sys.argv[4] != '')
    sys.exit(0 if ok else 1)
elif cmd == 'validate':               # validate FILE UUID MAJOR: js/misc/extensionUtils.js (50.6)
    m = load(sys.argv[2])
    uuid, major = sys.argv[3], sys.argv[4]
    for prop, kind in (('uuid', 'string'), ('name', 'string'), ('description', 'string'),
                       ('shell-version', 'string array')):
        v = m.get(prop)
        if v is None or v is False or v == '' or v == 0:
            sys.exit('missing "%s" property in metadata.json' % prop)
        if kind == 'string' and not isinstance(v, str):
            sys.exit('property "%s" is not of type string' % prop)
        if kind == 'string array' and not (isinstance(v, list) and len(v) > 0
                                           and all(isinstance(e, str) for e in v)):
            sys.exit('property "%s" is not of type string array' % prop)
    if m['uuid'] != uuid:
        sys.exit('UUID "%s" from metadata.json does not match directory name "%s"' % (m['uuid'], uuid))
    # js/ui/extensionSystem.js _isOutOfDate(): some(v => v.startsWith(major))
    if not any(v.startswith(major) for v in m['shell-version']):
        sys.exit('shell-version %s does not include the running Shell %s' % (m['shell-version'], major))
else:
    sys.exit('bad command')
PYEOF
)
pyjson() { python3 -I -c "$PY" "$@"; }

# rename_noreplace SRC DST: renameat2(RENAME_NOREPLACE). Unlike rename(2), it fails if DST exists in any
# form, even as an empty directory. No fallback: on a filesystem without RENAME_NOREPLACE it fails.
RENAME_PY=$(cat <<'PYEOF'
import ctypes, os, sys
libc = ctypes.CDLL(None, use_errno=True)
AT_FDCWD, RENAME_NOREPLACE = -100, 1
src, dst = (os.fsencode(a) for a in sys.argv[1:3])
if libc.renameat2(AT_FDCWD, src, AT_FDCWD, dst, RENAME_NOREPLACE) != 0:
    e = ctypes.get_errno()
    sys.exit('rename %s -> %s: %s' % (sys.argv[1], sys.argv[2], os.strerror(e)))
PYEOF
)
rename_noreplace() { python3 -I -c "$RENAME_PY" "$1" "$2"; }

# canon PATH: realpath -m, NUL-delimited so a trailing newline survives; refuses a path with a newline.
canon() {
    local p
    [[ $1 != *$'\n'* ]] || return 1
    IFS= read -r -d '' p < <(realpath -m -z -- "$1") || return 1
    [[ -n $p && $p != *$'\n'* ]] || return 1
    printf '%s' "$p"
}

# --- settings helper (gjs): one delay()/apply() transaction on org.gnome.shell -----------------
SWITCH_JS=$(cat <<'JSEOF'
import Gio from 'gi://Gio';
import {programArgs, exit} from 'system';

// args: MODE FORK_UUID ORIGINAL_UUID [plan]
//   MODE check    : schema present, both keys writable
//   MODE switch   : select the fork, deselect the original
//   MODE restore  : select the original, deselect the fork
//   4th arg 'plan': read and print, change nothing
const [mode, forkUuid, origUuid, planOnly] = programArgs;
const SCHEMA = 'org.gnome.shell';
const ENABLED = 'enabled-extensions';
const DISABLED = 'disabled-extensions';

function fail(msg) {
    printerr(`error: ${msg}`);
    exit(1);
}

const sameLists = (a, b) => a.length === b.length && a.every((v, i) => v === b[i]);
const fmt = l => `[${l.map(u => `'${u}'`).join(', ')}]`;
const without = (list, id) => list.filter(u => u !== id);
const firstOnly = (list, id) => {
    let seen = false;
    return list.filter(u => u !== id || (!seen && (seen = true)));
};
const ensure = (list, id) => {
    const l = firstOnly(list, id);
    if (!l.includes(id))
        l.push(id);
    return l;
};

const source = Gio.SettingsSchemaSource.get_default();
if (!source || !source.lookup(SCHEMA, true))
    fail(`schema ${SCHEMA} is not installed`);

if (!['check', 'switch', 'restore'].includes(mode))
    fail(`bad mode ${mode}`);

const settings = new Gio.Settings({schema_id: SCHEMA});
for (const key of [ENABLED, DISABLED]) {
    if (!settings.is_writable(key))
        fail(`${SCHEMA} ${key} is not writable (locked by an administrator?)`);
}
if (mode === 'check')
    exit(0);

if (settings.get_boolean('disable-user-extensions'))
    print('note: disable-user-extensions is on, so no user extension loads until it is turned off');

const [on, off] = mode === 'switch' ? [forkUuid, origUuid] : [origUuid, forkUuid];

if (planOnly !== 'plan')
    settings.delay();

try {
    // Read immediately before setting.
    const enabled = settings.get_strv(ENABLED);
    const disabled = settings.get_strv(DISABLED);
    const wantEnabled = ensure(without(enabled, off), on);
    const wantDisabled = ensure(without(disabled, on), off);

    print(`${ENABLED}: ${fmt(enabled)} -> ${fmt(wantEnabled)}`);
    print(`${DISABLED}: ${fmt(disabled)} -> ${fmt(wantDisabled)}`);
    if (planOnly === 'plan')
        exit(0);

    if (!settings.set_strv(ENABLED, wantEnabled) || !settings.set_strv(DISABLED, wantDisabled)) {
        settings.revert();
        fail(`could not set ${ENABLED}/${DISABLED}; nothing was applied`);
    }
    settings.apply();
    Gio.Settings.sync();

    const fresh = new Gio.Settings({schema_id: SCHEMA});
    const gotEnabled = fresh.get_strv(ENABLED);
    const gotDisabled = fresh.get_strv(DISABLED);
    if (!sameLists(gotEnabled, wantEnabled) || !sameLists(gotDisabled, wantDisabled)) {
        printerr(`error: read-back differs from what was intended; the lists now hold:\n  ${ENABLED}: ${fmt(gotEnabled)}\n  ${DISABLED}: ${fmt(gotDisabled)}`);
        exit(1);
    }
    print('read back OK');
} catch (e) {
    if (planOnly !== 'plan') {
        try {
            settings.revert();
        } catch {
            // revert after a failed apply has nothing left to revert
        }
    }
    fail(`${e.message ?? e}`);
}
JSEOF
)

# gsettings_switch MODE [plan]
gsettings_switch() {
    local helper="$TMPD/switch.js"
    printf '%s\n' "$SWITCH_JS" >"$helper"
    gjs -m "$helper" "$1" "$UUID" "$ORIGINAL_UUID" "${2:-}"
}

# Opens a schema the way the Shell does for an extension (js/extensions/sharedInternals.js): from the
# extension's own compiled schemas/ dir only (no fallback to system schemas), and it must have a fixed
# path (the Shell builds a Gio.Settings without a path).
SCHEMA_JS=$(cat <<'JSEOF'
import Gio from 'gi://Gio';
import {programArgs, exit} from 'system';

const [dir, id] = programArgs;
try {
    const source = Gio.SettingsSchemaSource.new_from_directory(dir, null, false);
    const schema = source.lookup(id, false);
    if (!schema) {
        printerr(`schema ${id} is not in the compiled schemas of ${dir}`);
        exit(1);
    }
    if (schema.get_path() === null) {
        printerr(`schema ${id} is relocatable (no fixed path)`);
        exit(1);
    }
} catch (e) {
    printerr(`${dir}: ${e.message ?? e}`);
    exit(1);
}
JSEOF
)
# check_schema DIR ID: DIR holds a compiled schema ID with a fixed path
check_schema() {
    local helper="$TMPD/schema.js"
    printf '%s\n' "$SCHEMA_JS" >"$helper"
    gjs -m "$helper" "$1" "$2"
}

# --- argument parsing ---------------------------------------------------------------------------
while (($#)); do
    case $1 in
        -h|--help) usage; exit 0 ;;
        --dry-run) DRY_RUN=1 ;;
        --restore-original) RESTORE=1 ;;
        --extensions-dir|--pack-only)
            # The value must be present and must not be another option (use ./-dir for such a name).
            (($# >= 2)) && [[ -n $2 && $2 != -* ]] || die "$1 needs a directory argument, not '${2-}'"
            if [[ $1 == --pack-only ]]; then PACK_ONLY=$2; else EXT_DIR=$2; fi
            shift ;;
        --extensions-dir=*|--pack-only=*)
            [[ -n ${1#*=} ]] || die "${1%%=*} needs a non-empty directory"
            if [[ $1 == --pack-only=* ]]; then PACK_ONLY=${1#*=}; else EXT_DIR=${1#*=}; fi ;;
        *) usage >&2; die "unknown argument: $1" ;;
    esac
    shift
done

[[ -n $EXT_DIR ]] || die '--extensions-dir is empty'
if [[ -n $PACK_ONLY ]]; then
    ((RESTORE == 0)) || die '--pack-only and --restore-original cannot be combined'
    ((DRY_RUN == 0)) || die '--pack-only and --dry-run cannot be combined'
fi

((EUID != 0)) || die 'refusing to run as root: this installs into your own session'

NEEDED=(zip unzip msgfmt glib-compile-schemas gsettings gjs python3 flock mktemp realpath)
for cmd in "${NEEDED[@]}"; do
    command -v "$cmd" >/dev/null 2>&1 || die "missing command: $cmd"
done

# Resolved later, under the lock (resolve_ext_dirs); a newline is refused up front, before the build.
EXT_DIR_RAW=$EXT_DIR
[[ $EXT_DIR_RAW != *$'\n'* ]] || die 'the extensions dir path contains a newline; refusing'
TMPD=$(mktemp -d "${TMPDIR:-/tmp}/vitals-fork-install.XXXXXX")

# --- identity of this fork, from ./metadata.json ------------------------------------------------
META="$ROOT/metadata.json"
[[ -f $META ]] || die "no metadata.json in $ROOT"
UUID=$(pyjson get "$META" uuid) || die "cannot read uuid from $META"
URL=$(pyjson get "$META" url) || die "cannot read url from $META"
DOMAIN=$(pyjson get "$META" gettext-domain) || die "cannot read gettext-domain from $META"
SCHEMA_ID=$(pyjson get "$META" settings-schema) || die "cannot read settings-schema from $META"

[[ -n $UUID ]] || die "uuid in $META is empty"
[[ $UUID =~ ^[A-Za-z0-9_][A-Za-z0-9._-]*@[A-Za-z0-9][A-Za-z0-9._-]*$ ]] \
    || die "uuid '$UUID' in $META is not of the form name@namespace"
[[ ${UUID,,} != "${ORIGINAL_UUID,,}" ]] \
    || die "uuid in $META is the original's ($ORIGINAL_UUID); this script never touches the original"
[[ -n $URL ]] || die "url in $META is empty"
[[ -n $DOMAIN ]] || die "gettext-domain in $META is empty"
[[ -n $SCHEMA_ID ]] || die "settings-schema in $META is missing, empty or not a string"

# --- zip build ----------------------------------------------------------------------------------
# Same file set as .github/workflows/main.yml, except schemas/gschemas.compiled is included.
build_zip() {
    local out=$1 src="$TMPD/src" e po bundle_uuid
    mkdir "$src"
    (
        cd "$ROOT"
        shopt -s nullglob
        for e in *; do   # `*` skips dotfiles, as in the workflow's `zip -r *`
            case $e in
                README.md|AGENTS.md|howtouse.gif|tools|*.zip) continue ;;
            esac
            cp -a -- "$e" "$src/"
        done
    )
    # Build output from an earlier --pack-only into a dir inside the checkout (e.g. dist/) is not payload.
    find "$src" -name '*.shell-extension.zip' -type f -delete
    find "$src" -mindepth 1 -type d -empty -delete
    # A symlink in the payload could make the compile steps below write outside the temp tree.
    local link
    link=$(find "$src" -type l -print -quit)
    [[ -z $link ]] || die "the working tree contains a symlink (${link#"$src"/}); refusing to build"
    # Compile catalogs the way the workflow does, then drop the sources.
    for po in "$src"/locale/*/LC_MESSAGES/"$DOMAIN".po; do
        [[ -e $po ]] || continue
        msgfmt "$po" -o "${po%.po}.mo" || die "msgfmt failed for ${po#"$src"/}"
    done
    if [[ -d $src/locale ]]; then
        find "$src/locale" \( -name '*.po' -o -name '*.pot' \) -type f -delete
    fi
    [[ -f $src/extension.js ]] || die 'extension.js is missing from the working tree'
    if [[ -d $src/schemas ]]; then
        rm -f -- "$src/schemas/gschemas.compiled"
        glib-compile-schemas --strict "$src/schemas" || die 'glib-compile-schemas failed'
    fi
    if [[ -n $SCHEMA_ID ]]; then   # glib-compile-schemas exits 0 when there is no .gschema.xml at all
        compgen -G "$src/schemas/*.gschema.xml" >/dev/null || die "no schemas/*.gschema.xml in the working tree, but metadata.json declares $SCHEMA_ID"
        [[ -f $src/schemas/gschemas.compiled ]] || die 'schemas/gschemas.compiled was not produced'
        check_schema "$src/schemas" "$SCHEMA_ID" || die "schema $SCHEMA_ID is not usable from the bundle's schemas/"
    fi
    rm -f -- "$out"
    (cd "$src" && zip -q -r -X "$out" .) || die 'zip failed'
    bundle_uuid=$(unzip -p "$out" metadata.json | pyjson_stdin) || die 'bundle has no readable metadata.json'
    [[ $bundle_uuid == "$UUID" ]] || die "bundle metadata.json uuid '$bundle_uuid' differs from '$UUID'"
}
# uuid of a metadata.json piped on stdin
pyjson_stdin() {
    local f="$TMPD/bundle-metadata.json"
    cat >"$f"
    pyjson get "$f" uuid
}

# --- helpers on installed copies ----------------------------------------------------------------
# Resolves the user extensions dir (EXT_DIR) and the system ones (SYS_EXT_DIRS). Called under the lock, right
# before the checks that use them, so a symlink retargeted while the lock was awaited is seen.
resolve_ext_dirs() {
    # canon prints no trailing newline, so this command substitution loses nothing.
    EXT_DIR=$(canon "$EXT_DIR_RAW") || die 'the extensions dir path contains a newline (or cannot be resolved); refusing'
    load_system_ext_dirs
}

# Fills SYS_EXT_DIRS with each resolved system extensions dir. Split on ':' only: no glob expansion, and
# -d '' so a newline inside an entry does not end the read. Runs in the main shell, so die stops the script
# (a refusal inside a process substitution would only drop the entry).
SYS_EXT_DIRS=()
load_system_ext_dirs() {
    local d dirs
    SYS_EXT_DIRS=()
    IFS=: read -r -d '' -a dirs < <(printf '%s' "${XDG_DATA_DIRS:-/usr/local/share:/usr/share}") || true
    for d in "${dirs[@]}"; do
        [[ -n $d ]] || continue
        d=$(canon "$d/gnome-shell/extensions") \
            || die "a system extensions dir from XDG_DATA_DIRS has a newline in its (resolved) path; refusing"
        [[ $d == "$EXT_DIR" ]] && continue
        SYS_EXT_DIRS+=("$d")
    done
}

is_this_fork() { [[ -f $1/metadata.json ]] && pyjson same "$1/metadata.json" "$UUID" "$URL" 2>/dev/null; }

# The Shell ignores the whole user extensions dir when org.gnome.shell allow-extension-installation is false
# (js/ui/extensionSystem.js _loadExtensions: collectFromDatadirs('extensions', includeUserDir)).
USER_DIR_ACTIVE=1
read_policy() {
    local v
    v=$(gsettings get org.gnome.shell allow-extension-installation 2>/dev/null) \
        || die 'cannot read org.gnome.shell allow-extension-installation'
    if [[ $v == false ]]; then USER_DIR_ACTIVE=0; fi
}

# Every copy under the fork's uuid must be this fork. The user copy counts even when the policy makes the
# Shell ignore the user dir: a copy loaded earlier in this session keeps running until the next login.
check_fork_owned_everywhere() {
    local d
    if [[ -e $EXT_DIR/$UUID ]]; then
        is_this_fork "$EXT_DIR/$UUID" || die "$EXT_DIR/$UUID is not this fork (uuid and url differ); not touching the selection"
    fi
    for d in "${SYS_EXT_DIRS[@]}"; do
        if [[ -e $d/$UUID ]]; then
            is_this_fork "$d/$UUID" || die "$d/$UUID is not this fork (uuid and url differ); not touching the selection"
        fi
    done
}

# The copy of a uuid the Shell would load: user dir first, a system dir only if there is no user copy.
find_loaded_copy() {
    local uuid=$1 d
    if ((USER_DIR_ACTIVE)) && [[ -d $EXT_DIR/$uuid ]]; then printf '%s\n' "$EXT_DIR/$uuid"; return 0; fi
    for d in "${SYS_EXT_DIRS[@]}"; do
        if [[ -d $d/$uuid ]]; then printf '%s\n' "$d/$uuid"; return 0; fi
    done
    return 1
}

take_lock() {
    local dir=${XDG_RUNTIME_DIR:-}
    [[ -n $dir && -d $dir ]] || die 'XDG_RUNTIME_DIR is not set; no place for the lock file'
    exec 9>"$dir/vitals-fork-install.lock"
    flock -w 30 9 || die "another $SCRIPT run holds $dir/vitals-fork-install.lock"
}

validate_bundle_dir() {
    local dir=$1
    pyjson same "$dir/metadata.json" "$UUID" "$URL" || die "staged metadata.json does not carry uuid $UUID and url $URL"
    [[ -f $dir/extension.js ]] || die 'staged copy has no extension.js'
    if [[ -n $SCHEMA_ID ]]; then
        [[ -d $dir/schemas ]] || die 'staged copy has no schemas/ dir'
        glib-compile-schemas --strict "$dir/schemas" || die 'glib-compile-schemas failed on the staged copy'
        [[ -f $dir/schemas/gschemas.compiled ]] || die 'staged copy has no schemas/gschemas.compiled'
        check_schema "$dir/schemas" "$SCHEMA_ID" || die "schema $SCHEMA_ID cannot be opened from the staged copy"
    fi
}

hint() {
    if [[ $1 == switch ]]; then
        cat <<EOF

Pending: the fork runs only in a fresh Shell (the Shell finds extensions installed to disk at startup).
The running Shell switches the original off at once, so the top bar shows no Vitals until then.
  Wayland: log out and back in.
  X11:     press Alt+F2, type r, Enter.
Go back with: tools/$SCRIPT --restore-original
EOF
    else
        cat <<EOF

Pending: if the fork was already loaded, the original runs only in a fresh Shell.
  Wayland: log out and back in.
  X11:     press Alt+F2, type r, Enter.
EOF
    fi
    echo 'Note: do not toggle other extensions while this script runs (dconf has no compare-and-swap).'
}

# --- pack only ----------------------------------------------------------------------------------
if [[ -n $PACK_ONLY ]]; then
    mkdir -p -- "$PACK_ONLY"
    build_zip "$TMPD/bundle.zip"
    if [[ -d $PACK_ONLY/$UUID.shell-extension.zip ]]; then
        die "$PACK_ONLY/$UUID.shell-extension.zip is a directory; not overwriting it"
    fi
    mv -f -T -- "$TMPD/bundle.zip" "$PACK_ONLY/$UUID.shell-extension.zip"
    info "wrote $PACK_ONLY/$UUID.shell-extension.zip"
    exit 0
fi

# --- restore original ---------------------------------------------------------------------------
if ((RESTORE)); then
    ((DRY_RUN)) || take_lock
    read_policy
    resolve_ext_dirs   # under the lock, right before the checks that use them
    ((USER_DIR_ACTIVE)) || info 'note: allow-extension-installation is off; the Shell ignores the user extensions dir'

    # 1. the fork's uuid: deselecting it affects every location, so every copy must be this fork
    check_fork_owned_everywhere

    # 2. the original must be installed and loadable, as the Shell would load it
    orig=$(find_loaded_copy "$ORIGINAL_UUID") || die "the original ($ORIGINAL_UUID) is not installed; lists unchanged"
    shell_version=$(gnome-shell --version 2>/dev/null) || die 'cannot run gnome-shell --version'
    major=$(sed -n -E 's/^[^0-9]*([0-9]+).*/\1/p' <<<"$shell_version")
    [[ -n $major ]] || die "cannot read the Shell major version from '$shell_version'"
    pyjson validate "$orig/metadata.json" "$ORIGINAL_UUID" "$major" \
        || die "original at $orig is not loadable (metadata.json); lists unchanged"
    [[ -f $orig/extension.js ]] || die "original at $orig has no extension.js; lists unchanged"
    orig_schema=$(pyjson get "$orig/metadata.json" settings-schema) \
        || die "original at $orig: unreadable or malformed settings-schema; lists unchanged"
    [[ -n $orig_schema ]] || die "original at $orig declares no settings-schema (missing or not a string); lists unchanged"
    check_schema "$orig/schemas" "$orig_schema" \
        || die "original at $orig: schema $orig_schema cannot be opened from $orig/schemas; lists unchanged"
    info "original OK: $orig (Shell $major)"

    gsettings_switch check
    if ((DRY_RUN)); then
        info '+ gsettings transaction on org.gnome.shell (delay/apply, read back):'
        gsettings_switch restore plan
    else
        gsettings_switch restore
    fi
    ((DRY_RUN)) || hint restore
    exit 0
fi

# --- install ------------------------------------------------------------------------------------
build_zip "$TMPD/bundle.zip"
info "built $UUID bundle ($(unzip -Z1 "$TMPD/bundle.zip" | wc -l) entries)"

((DRY_RUN)) || take_lock
read_policy
resolve_ext_dirs   # under the lock, right before the checks that use them
((USER_DIR_ACTIVE)) || die 'org.gnome.shell allow-extension-installation is off: the Shell ignores the user extensions dir, so an installed fork would never load; nothing changed'

# Ownership of every copy we would replace or shadow.
TARGET="$EXT_DIR/$UUID"
if [[ -L $TARGET ]]; then
    die "$TARGET is a symlink; remove it yourself first"
fi
TARGET_EXISTS=0
if [[ -e $TARGET ]]; then
    [[ -d $TARGET ]] || die "$TARGET exists and is not a directory"
    is_this_fork "$TARGET" || die "$TARGET exists but is not this fork (uuid and url differ); not touching it"
    TARGET_EXISTS=1
fi
for d in "${SYS_EXT_DIRS[@]}"; do
    if [[ -e $d/$UUID ]]; then
        is_this_fork "$d/$UUID" || die "$d/$UUID would be shadowed but is not this fork; not touching anything"
    fi
done

gsettings_switch check   # keys writable? (reads only)

if ((TARGET_EXISTS)); then
    mv_help=$(mv --help 2>&1) || true
    [[ $mv_help == *--exchange* ]] || die 'this mv has no --exchange; cannot replace the old copy atomically'
fi

# Stage, inside the extensions dir (same filesystem).
if ((DRY_RUN)); then
    run mkdir -p -- "$EXT_DIR"
    STAGE_DISPLAY="$EXT_DIR/.$UUID.stage.XXXXXX"
    CHECK_DIR="$TMPD/check"
    mkdir "$CHECK_DIR"
    unzip -q "$TMPD/bundle.zip" -d "$CHECK_DIR"
    validate_bundle_dir "$CHECK_DIR"
    run mktemp -d "$STAGE_DISPLAY"
    run unzip -q "$TMPD/bundle.zip" -d "$STAGE_DISPLAY"
    run chmod 755 "$STAGE_DISPLAY"
    run glib-compile-schemas --strict "$STAGE_DISPLAY/schemas"
    if ((TARGET_EXISTS)); then
        run mv -T --exchange -- "$STAGE_DISPLAY" "$TARGET"
        info "# then, only if $STAGE_DISPLAY (the displaced copy) is this fork (uuid + url); else exchange back and stop:"
        run rm -rf -- "$STAGE_DISPLAY"
    else
        run rename_noreplace "$STAGE_DISPLAY" "$TARGET"
    fi
    info '+ gsettings transaction on org.gnome.shell (delay/apply, read back):'
    gsettings_switch switch plan
    info '(dry run: nothing was changed)'
    exit 0
fi

mkdir -p -- "$EXT_DIR"
# Only this run's own staging dir is ever deleted. Say so if a killed run left one behind
# (the Shell logs it as a broken extension at login); it is not removed automatically.
for old in "$EXT_DIR/.$UUID.stage."*; do
    if [[ -d $old ]]; then
        info "note: leftover staging dir $old (from an interrupted run?); remove it by hand once you have checked it"
    fi
done

STAGE=$(mktemp -d "$EXT_DIR/.$UUID.stage.XXXXXX")
STAGE_ID=$(stat -c '%d:%i' -- "$STAGE")
chmod 755 "$STAGE"
unzip -q "$TMPD/bundle.zip" -d "$STAGE"
validate_bundle_dir "$STAGE"

# Publish with one rename. The mode follows the ownership check above: whatever appeared at TARGET since
# then must not be replaced (first install) or deleted (reinstall).
# From the exchange on, the exit trap leaves STAGE alone unless it still is the staged dir (is_staged_copy),
# so an interruption never deletes a copy that was not verified.
if ((TARGET_EXISTS)); then
    if ! mv -T --exchange -- "$STAGE" "$TARGET"; then
        is_staged_copy "$STAGE" && die "could not exchange $STAGE and $TARGET; previous copy untouched"
        die "mv --exchange failed, and $STAGE no longer holds the staged copy (it may hold what was at $TARGET): kept for you to check; settings unchanged"
    fi
    # STAGE now holds the displaced copy. Delete it only if it still is this fork.
    if [[ -L $STAGE || ! -d $STAGE ]] || ! is_this_fork "$STAGE"; then
        if mv -T --exchange -- "$STAGE" "$TARGET"; then
            is_staged_copy "$STAGE" \
                && die "$TARGET was replaced by something that is not this fork while installing; put it back, nothing else changed"
            die "$TARGET was replaced by something that is not this fork while installing; that copy is back at $TARGET, but $STAGE now holds another copy that appeared at $TARGET meanwhile: kept for you to check; settings unchanged"
        fi
        die "$TARGET was replaced by something that is not this fork while installing, and exchanging it back failed: it is now at $STAGE; it is kept there, $TARGET holds the new fork copy; settings unchanged"
    fi
    rm -rf -- "$STAGE"
else
    rename_noreplace "$STAGE" "$TARGET" \
        || die "could not move $STAGE to $TARGET (did something appear at $TARGET?); nothing replaced, settings unchanged"
fi
STAGE=''
info "installed $TARGET"

gsettings_switch switch
hint switch
