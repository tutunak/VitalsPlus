#!/usr/bin/env bash
# Throwaway-environment tests for tools/install.sh. Never touches the real session:
# every run uses a keyfile gsettings backend under a temp XDG_CONFIG_HOME and a temp extensions dir.
#
#   bash tools/tests/install/run.sh
#
# Needs a copy of the original Vitals to copy from (read only): VITALS_ORIG_SRC, default
# ~/.local/share/gnome-shell/extensions/Vitals@CoreCoding.com. The work dir (under TMPDIR) is
# deleted when every check passes and kept for inspection otherwise. Exit status: 0 if all pass.
set -uo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
REPO=$(cd "$HERE/../../.." && pwd -P)
INSTALL=$REPO/tools/install.sh
STUBS=$HERE/stubs
RACE=$HERE/race
ORIG=Vitals@CoreCoding.com
FORK=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["uuid"])' "$REPO/metadata.json")
FORKURL=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["url"])' "$REPO/metadata.json")
DOMAIN=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["gettext-domain"])' "$REPO/metadata.json")
SCHEMA=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["settings-schema"])' "$REPO/metadata.json")
# The uuid this tree had before the rename to Vitals Plus and the url its metadata carried; install.sh deselects it.
PREV=vitals-fork@tutunak.github.io
PREVURL=https://github.com/tutunak/Vitals
# The settings path of the original and the previous uuid (--migrate-settings copies from it), as keyfile groups.
OLDG=org/gnome/shell/extensions/vitals
NEWG=$(python3 -c 'import sys,xml.etree.ElementTree as E;print(E.parse(sys.argv[1]).getroot().find("schema").get("path").strip("/"))' \
    "$REPO/schemas/$SCHEMA.gschema.xml")
REAL_ORIG=$(realpath -e -- "${VITALS_ORIG_SRC:-$HOME/.local/share/gnome-shell/extensions/$ORIG}") \
    || { echo "no original Vitals to copy (set VITALS_ORIG_SRC)"; exit 2; }
REAL_MV=$(command -v mv)
[[ -d $REAL_ORIG && -f $REAL_ORIG/metadata.json ]] || { echo "no original Vitals to copy at $REAL_ORIG (set VITALS_ORIG_SRC)"; exit 2; }
# The tests modify their copies; a symlink copied by cp -a would send those writes into the source.
[[ -z $(find "$REAL_ORIG" -type l -print -quit) ]] || { echo "refusing: $REAL_ORIG contains symlinks"; exit 2; }
S=$(mktemp -d "${TMPDIR:-/tmp}/vitals-install-tests.XXXXXX")
# install.sh's own temp dirs go here too (a killed run cannot clean up after itself).
mkdir "$S/tmp"; export TMPDIR=$S/tmp
PASS=0; FAIL=0
echo "work dir: $S"

ok()   { PASS=$((PASS+1)); echo "PASS: $*"; }
bad()  { FAIL=$((FAIL+1)); echo "FAIL: $*"; }
check() { # check DESC CMD...
    local d=$1; shift
    if "$@"; then ok "$d"; else bad "$d"; fi
}

new_env() { # fresh isolated env; sets T, EXT, SYS
    T=$(mktemp -d "$S/run.XXXXXX")
    EXT=$T/ext; SYS=$T/sys
    mkdir -p "$EXT" "$T/cfg" "$T/run" "$T/data" "$SYS/gnome-shell/extensions"
    export GSETTINGS_BACKEND=keyfile XDG_CONFIG_HOME=$T/cfg XDG_RUNTIME_DIR=$T/run XDG_DATA_HOME=$T/data
    export XDG_DATA_DIRS=$SYS:/usr/share
    unset TEST_FAULT
    fixture "$REAL_ORIG" "$EXT/$ORIG"
}
# fixture SRC DEST: copy a tree for a test to modify; stop the whole run if the copy fails or holds a symlink
fixture() {
    cp -a -- "$1" "$2" || { echo "FATAL: cannot copy $1 to $2"; exit 2; }
    [[ -z $(find "$2" -type l -print -quit) ]] || { echo "FATAL: $2 holds a symlink"; exit 2; }
}
mkfake() { # fresh copy of the tree (no symlinks) with a copy of the installer
    rm -rf "$S/fakerepo"; mkdir "$S/fakerepo"
    (cd "$REPO" && cp -a extension.js metadata.json schemas helpers menuItem.js prefs.js stylesheet.css values.js sensors.js "$S/fakerepo/") \
        || { echo "FATAL: cannot copy the tree"; exit 2; }
    [[ -z $(find "$S/fakerepo" -type l -print -quit) ]] || { echo "FATAL: the tree copy holds a symlink"; exit 2; }
    mkdir "$S/fakerepo/tools"; cp "$INSTALL" "$S/fakerepo/tools/install.sh"
}
guard() { [[ $GSETTINGS_BACKEND == keyfile && $XDG_CONFIG_HOME == "$S"/* && $EXT == "$S"/* ]] || { echo "ENV GUARD FAILED"; exit 99; }; }
seed() { guard; gsettings set org.gnome.shell enabled-extensions "$1"; gsettings set org.gnome.shell disabled-extensions "$2"; }
lists() { guard; echo "$(gsettings get org.gnome.shell enabled-extensions) | $(gsettings get org.gnome.shell disabled-extensions)"; }
tree_hash() { (cd "$1" && find . -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum; find . | sort | sha256sum); }
inst() { guard; "$INSTALL" --extensions-dir "$EXT" "$@"; }

echo "=== 1. switch / switch again / restore / restore-before-first-login"
new_env
seed "['a@x', '$ORIG', 'b@y']" "['$FORK', 'c@z']"
h0=$(tree_hash "$EXT/$ORIG")
inst >"$T/out1" 2>&1; rc=$?
check "install exit 0" test $rc -eq 0
exp="['a@x', 'b@y', '$FORK'] | ['c@z', '$ORIG']"
check "switch lists: $(lists)" test "$(lists)" = "$exp"
check "fork installed" test -f "$EXT/$FORK/extension.js"
check "fork metadata uuid" grep -q "\"uuid\": \"$FORK\"" "$EXT/$FORK/metadata.json"
check "fork schemas compiled" test -f "$EXT/$FORK/schemas/gschemas.compiled"
check "fork mo present" test -f "$EXT/$FORK/locale/de/LC_MESSAGES/$DOMAIN.mo"
check "no .po/.pot/README/AGENTS/tools in install" bash -c "! (ls $EXT/$FORK/locale/*/LC_MESSAGES/*.po $EXT/$FORK/locale/$DOMAIN.pot $EXT/$FORK/README.md $EXT/$FORK/AGENTS.md $EXT/$FORK/howtouse.gif $EXT/$FORK/tools) 2>/dev/null"
check "stage dir gone" bash -c "! ls -d $EXT/.$FORK.stage.* 2>/dev/null"
check "dir perms 755" test "$(stat -c %a "$EXT/$FORK")" = 755
check "install output has hint" grep -q 'log out and back in' "$T/out1"
inst >"$T/out2" 2>&1; rc=$?
check "switch twice exit 0" test $rc -eq 0
check "switch twice idempotent: $(lists)" test "$(lists)" = "$exp"
check "second install used exchange (fork still there)" test -f "$EXT/$FORK/extension.js"
inst --restore-original >"$T/out3" 2>&1; rc=$?
check "restore exit 0 ($(tail -3 "$T/out3" | head -1))" test $rc -eq 0
exp2="['a@x', 'b@y', '$ORIG'] | ['c@z', '$FORK']"
check "restore lists: $(lists)" test "$(lists)" = "$exp2"
check "restore deletes nothing (fork still installed)" test -d "$EXT/$FORK"
inst --restore-original >/dev/null 2>&1; check "restore twice idempotent" test "$(lists)" = "$exp2"
check "original folder untouched" test "$h0" = "$(tree_hash "$EXT/$ORIG")"

echo "=== 2. restore before first login (fork not installed, not in lists)"
new_env
seed "['a@x', 'b@y']" "['q@r']"
inst --restore-original >"$T/out" 2>&1; rc=$?
check "exit 0" test $rc -eq 0
check "lists: $(lists)" test "$(lists)" = "['a@x', 'b@y', '$ORIG'] | ['q@r', '$FORK']"

echo "=== 3. non-writable key / failing setter / lost apply leave lists unchanged, exit non-zero"
for fault in readonly-enabled setter-false apply-lost; do
    new_env
    seed "['a@x', '$ORIG']" "['$FORK']"
    before=$(lists)
    TEST_FAULT=$fault PATH=$STUBS:$PATH inst >"$T/out" 2>&1; rc=$?
    check "$fault: exit non-zero (rc=$rc): $(grep -h 'error' "$T/out" | head -2 | tr '\n' ' ')" test $rc -ne 0
    check "$fault: lists unchanged ($(lists))" test "$(lists)" = "$before"
done
new_env
seed "['a@x', '$ORIG']" "['$FORK']"; before=$(lists)
TEST_FAULT=readonly-enabled PATH=$STUBS:$PATH inst >"$T/out" 2>&1; rc=$?
check "readonly: nothing installed (check runs before publish)" test ! -e "$EXT/$FORK"
TEST_FAULT=setter-false PATH=$STUBS:$PATH inst --restore-original >"$T/out" 2>&1; rc=$?
check "restore with failing setter: non-zero and unchanged" bash -c "test $rc -ne 0 && test '$(lists)' = '$before'"

echo "=== 4. bundle whose uuid is the original's is refused"
new_env
mkfake
sed -i "s/\"uuid\": \"$FORK\"/\"uuid\": \"$ORIG\"/" "$S/fakerepo/metadata.json"
seed "['a@x', '$ORIG']" "[]"; before=$(lists); h0=$(tree_hash "$EXT/$ORIG")
"$S/fakerepo/tools/install.sh" --extensions-dir "$EXT" >"$T/out" 2>&1; rc=$?
check "original uuid: exit non-zero ($(head -1 "$T/out"))" test $rc -ne 0
check "original uuid: lists unchanged" test "$(lists)" = "$before"
check "original uuid: original folder untouched" test "$h0" = "$(tree_hash "$EXT/$ORIG")"
check "original uuid: no stage dir" bash -c "! ls -d $EXT/.* 2>/dev/null | grep -q stage"
for bad_uuid in "" "noatsign" "a@" "@b" "../x@y" "a/b@c"; do
    sed -i "s|\"uuid\": \"[^\"]*\"|\"uuid\": \"$bad_uuid\"|" "$S/fakerepo/metadata.json"
    "$S/fakerepo/tools/install.sh" --extensions-dir "$EXT" >"$T/out" 2>&1; rc=$?
    check "bad uuid '$bad_uuid' refused ($(head -1 "$T/out" | cut -c1-70))" test $rc -ne 0
done
sed -i "s/\"uuid\": \"[^\"]*\"/\"uuid\": \"${ORIG,,}\"/" "$S/fakerepo/metadata.json"
"$S/fakerepo/tools/install.sh" --extensions-dir "$EXT" >"$T/out" 2>&1; rc=$?
check "case-variant of original refused" test $rc -ne 0
check "all refusals: lists unchanged" test "$(lists)" = "$before"

echo "=== 5. occupied target / system dir: unrelated extension refused"
new_env
seed "['a@x', '$ORIG']" "[]"; before=$(lists)
mkdir "$EXT/$FORK"; echo '{"uuid":"'$FORK'","name":"x","description":"d","shell-version":["50"],"url":"https://example.com/other"}' >"$EXT/$FORK/metadata.json"; echo keep >"$EXT/$FORK/extension.js"
h1=$(tree_hash "$EXT/$FORK")
inst >"$T/out" 2>&1; rc=$?
check "occupied (same uuid, other url): refused ($(head -1 "$T/out" | cut -c1-90))" test $rc -ne 0
check "occupied: folder + lists untouched" bash -c "test '$h1' = '$(tree_hash "$EXT/$FORK")' && test '$(lists)' = '$before'"
echo '{"uuid":"other@x","name":"x","description":"d","shell-version":["50"],"url":"'$FORKURL'"}' >"$EXT/$FORK/metadata.json"
inst >"$T/out" 2>&1; rc=$?
check "occupied (other uuid, same url): refused" test $rc -ne 0
printf 'not json' >"$EXT/$FORK/metadata.json"; inst >"$T/out" 2>&1; rc=$?
check "occupied (garbage metadata): refused" test $rc -ne 0
rm -rf "$EXT/$FORK"; ln -s "$T" "$EXT/$FORK"; inst >"$T/out" 2>&1; rc=$?
check "occupied (symlink): refused ($(head -1 "$T/out" | cut -c1-70))" test $rc -ne 0
rm "$EXT/$FORK"
mkdir -p "$SYS/gnome-shell/extensions/$FORK"; echo '{"uuid":"'$FORK'","name":"sys","description":"d","shell-version":["50"],"url":"https://example.com/sys"}' >"$SYS/gnome-shell/extensions/$FORK/metadata.json"
inst >"$T/out" 2>&1; rc=$?
check "system dir holds unrelated ext under fork uuid: refused ($(head -1 "$T/out" | cut -c1-90))" test $rc -ne 0
check "system refusal: nothing installed, lists unchanged" bash -c "test ! -e '$EXT/$FORK' && test '$(lists)' = '$before'"
echo "-- restore with unrelated copy under the fork uuid"
mkdir "$EXT/$FORK"; echo '{"uuid":"'$FORK'","name":"x","description":"d","shell-version":["50"],"url":"https://example.com/other"}' >"$EXT/$FORK/metadata.json"
inst --restore-original >"$T/out" 2>&1; rc=$?
check "restore: unrelated user copy refused ($(head -1 "$T/out" | cut -c1-90))" test $rc -ne 0
check "restore refusal: lists unchanged" test "$(lists)" = "$before"
rm -rf "$EXT/$FORK"
inst --restore-original >"$T/out" 2>&1; rc=$?
check "restore: unrelated SYSTEM copy under the fork uuid refused" test $rc -ne 0
check "restore system refusal: lists unchanged" test "$(lists)" = "$before"

echo "=== 6. interrupted reinstall keeps the previous fork folder"
new_env
seed "['a@x', '$ORIG']" "[]"
inst >/dev/null 2>&1
echo marker >"$EXT/$FORK/marker.txt"; h1=$(tree_hash "$EXT/$FORK"); before=$(lists)
mkdir -p "$T/mvstub"; cat >"$T/mvstub/mv" <<E
#!/bin/bash
# simulate the run being killed right before the publishing rename: the rename never happens
for a in "\$@"; do [[ \$a == --exchange ]] && { kill -9 \$PPID; exit 137; }; done
exec $REAL_MV "\$@"
E
chmod +x "$T/mvstub/mv"
PATH=$T/mvstub:$PATH inst >"$T/out" 2>&1; rc=$?
check "killed: exit non-zero (rc=$rc)" test $rc -ne 0
check "killed: previous fork folder intact" test "$h1" = "$(tree_hash "$EXT/$FORK")"
check "killed: marker still there" test -f "$EXT/$FORK/marker.txt"
check "killed: lists unchanged" test "$(lists)" = "$before"
check "killed: the new copy was staged, not published (stage dir has no marker)" bash -c "s=\$(ls -d $EXT/.$FORK.stage.* | head -1); test -f \"\$s/extension.js\" && test ! -f \"\$s/marker.txt\""
check "killed: stage dir left behind (cleaned next run)" bash -c "ls -d $EXT/.$FORK.stage.* >/dev/null 2>&1"
inst >"$T/out" 2>&1; rc=$?
check "next run succeeds, reports the leftover, does NOT delete it" bash -c "test $rc -eq 0 && ls -d $EXT/.$FORK.stage.* >/dev/null 2>&1 && grep -q 'leftover staging dir' '$T/out'"
check "after reinstall the marker is gone (new copy published)" test ! -f "$EXT/$FORK/marker.txt"

echo "=== 7. --restore-original refusals: both lists unchanged"
restore_fail() { # DESC  (env already prepared, original broken)
    local d=$1 before out
    before=$(lists)
    inst --restore-original >"$T/out" 2>&1; local rc=$?
    check "$d: exit non-zero ($(grep -m1 error "$T/out" | cut -c1-100))" test $rc -ne 0
    check "$d: lists unchanged" test "$(lists)" = "$before"
}
new_env; seed "['a@x', '$FORK']" "['$ORIG']"
rm -rf "$EXT/$ORIG"; restore_fail "original folder removed"
new_env; seed "['a@x', '$FORK']" "['$ORIG']"
rm "$EXT/$ORIG/schemas/gschemas.compiled"; restore_fail "gschemas.compiled removed"
new_env; seed "['a@x', '$FORK']" "['$ORIG']"
chmod u+w "$EXT/$ORIG/schemas/gschemas.compiled"; printf 'garbage garbage garbage' >"$EXT/$ORIG/schemas/gschemas.compiled"; restore_fail "gschemas.compiled invalid"
new_env; seed "['a@x', '$FORK']" "['$ORIG']"
sed -i 's/"name": "Vitals"/"name": 7/' "$EXT/$ORIG/metadata.json"; restore_fail "wrong-typed metadata (name: 7)"
new_env; seed "['a@x', '$FORK']" "['$ORIG']"
rm "$EXT/$ORIG/extension.js"; restore_fail "extension.js missing"
new_env; seed "['a@x', '$FORK']" "['$ORIG']"
sed -i 's/"description": "[^"]*"/"description": ""/' "$EXT/$ORIG/metadata.json"; restore_fail "empty description"
new_env; seed "['a@x', '$FORK']" "['$ORIG']"
python3 - "$EXT/$ORIG/metadata.json" <<'E'
import json,sys
p=sys.argv[1]; m=json.load(open(p)); m['shell-version']=['40','41']; json.dump(m,open(p,'w'))
E
restore_fail "shell-version without running major"
new_env; seed "['a@x', '$FORK']" "['$ORIG']"
python3 - "$EXT/$ORIG/metadata.json" <<'E'
import json,sys
p=sys.argv[1]; m=json.load(open(p)); m['shell-version']=[]; json.dump(m,open(p,'w'))
E
restore_fail "empty shell-version"
new_env; seed "['a@x', '$FORK']" "['$ORIG']"
python3 - "$EXT/$ORIG/metadata.json" <<'E'
import json,sys
p=sys.argv[1]; m=json.load(open(p)); m['uuid']='other@x'; json.dump(m,open(p,'w'))
E
restore_fail "metadata uuid differs from folder"
new_env; seed "['a@x', '$FORK']" "['$ORIG']"
fixture "$REAL_ORIG" "$SYS/gnome-shell/extensions/$ORIG"; rm "$EXT/$ORIG/schemas/gschemas.compiled"
restore_fail "valid SYSTEM copy behind a broken USER schema"
new_env; seed "['a@x', '$FORK']" "['$ORIG']"
mv "$EXT/$ORIG" "$SYS/gnome-shell/extensions/$ORIG"
inst --restore-original >"$T/out" 2>&1; rc=$?
check "system-only original is accepted (no user copy)" bash -c "test $rc -eq 0 && grep -q 'original OK: $SYS' '$T/out'"

echo "=== 8. --dry-run changes nothing"
new_env; seed "['a@x', '$ORIG']" "['$FORK']"; before=$(lists); hx=$(tree_hash "$EXT")
inst --dry-run >"$S/dryrun.out" 2>&1; rc=$?
check "dry-run exit 0" test $rc -eq 0
check "dry-run: ext dir + lists unchanged" bash -c "test '$hx' = '$(tree_hash "$EXT")' && test '$(lists)' = '$before'"
inst --restore-original --dry-run >"$S/dryrun-restore.out" 2>&1; rc=$?
check "dry-run restore exit 0, unchanged" bash -c "test $rc -eq 0 && test '$(lists)' = '$before' && test '$hx' = '$(tree_hash "$EXT")'"

echo "=== 9. misc"
new_env
inst --pack-only "$T/o" --restore-original >/dev/null 2>&1; check "pack-only + restore rejected" test $? -ne 0
inst --bogus >/dev/null 2>&1; check "unknown arg rejected" test $? -ne 0
inst --help >/dev/null 2>&1; check "--help exit 0" test $? -eq 0
# lock: the file the previous uuid's installer locks too. Hold it: a second run must wait.
LOCKF=$XDG_RUNTIME_DIR/vitals-fork-install.lock
exec 8>"$LOCKF"; flock 8
seed "['a@x', '$ORIG']" "[]"
( timeout 60 "$INSTALL" --extensions-dir "$EXT" >"$T/lockout" 2>&1 & echo $! >"$T/lockpid"; wait ) &
sleep 3
check "second run blocks while lock is held (nothing installed yet)" test ! -e "$EXT/$FORK"
flock -u 8; exec 8>&-
wait
check "after release it completes" test -f "$EXT/$FORK/extension.js"
exec 8>"$LOCKF"; flock 8; before=$(lists)
( timeout 60 "$INSTALL" --extensions-dir "$EXT" --restore-original >"$T/lockout2" 2>&1 ) &
sleep 3
check "restore blocks on the same lock (lists unchanged meanwhile)" test "$(lists)" = "$before"
flock -u 8; exec 8>&-
wait
check "after release restore completes: $(lists)" test "$(lists)" = "['a@x', '$ORIG'] | ['$FORK']"
( exec 8>"$LOCKF"; flock 8; exec sleep 60 ) & holder=$!
sleep 1
kill "$holder"; wait "$holder" 2>/dev/null
inst >"$T/out" 2>&1; rc=$?
check "a lock holder that was killed releases the lock: the next run completes (rc=$rc)" test $rc -eq 0

echo "=== 10. review round 1 regressions"
# F1: a foreign dir with the staging prefix survives an install
new_env; seed "['a@x', '$ORIG']" "[]"
mkdir "$EXT/.$FORK.stage.user-backup"; echo precious >"$EXT/.$FORK.stage.user-backup/marker"
inst >"$T/out" 2>&1; rc=$?
check "F1: install ok with a foreign .stage.* dir present" test $rc -eq 0
check "F1: foreign staging-prefixed dir and its marker survive" test -f "$EXT/.$FORK.stage.user-backup/marker"
# F2: option parsing
new_env; seed "['a@x', '$ORIG']" "[]"; before=$(lists)
for args in "--pack-only=" "--extensions-dir=" "--extensions-dir --dry-run" "--pack-only --dry-run" "--extensions-dir" "--pack-only" "--extensions-dir ''" ; do
    eval "\"$INSTALL\" $args" >"$T/out" 2>&1; rc=$?
    check "F2: '$args' rejected (rc=$rc)" test $rc -ne 0
done
check "F2: nothing installed, lists unchanged" bash -c "test ! -e '$EXT/$FORK' && test '$(lists)' = '$before' && ! ls -d --dry-run 2>/dev/null"
# F3: restore schema validation
restore_fail_keep() { # DESC; env prepared; expect refusal
    local d=$1 before; before=$(lists)
    inst --restore-original >"$T/out" 2>&1; local rc=$?
    check "$d: refused (rc=$rc) $(grep -m1 error "$T/out" | cut -c1-90 | sed "s#$S#<s>#g")" test $rc -ne 0
    check "$d: lists unchanged" test "$(lists)" = "$before"
}
new_env; seed "['a@x', '$FORK']" "['$ORIG']"
sed -i 's/"settings-schema": "[^"]*"/"settings-schema": 7/' "$EXT/$ORIG/metadata.json"; restore_fail_keep "F3 settings-schema is a number"
new_env; seed "['a@x', '$FORK']" "['$ORIG']"
python3 - "$EXT/$ORIG/metadata.json" <<'E2'
import json,sys
p=sys.argv[1]; m=json.load(open(p)); del m['settings-schema']; json.dump(m,open(p,'w'))
E2
restore_fail_keep "F3 settings-schema absent"
new_env; seed "['a@x', '$FORK']" "['$ORIG']"
# local compiled dir holds only ANOTHER schema; the declared id resolves globally (org.gnome.shell) but not locally
rm -rf "$EXT/$ORIG/schemas"; mkdir "$EXT/$ORIG/schemas"
cat >"$EXT/$ORIG/schemas/other.gschema.xml" <<'X'
<schemalist><schema id="org.example.other" path="/org/example/other/"><key name="k" type="b"><default>true</default></key></schema></schemalist>
X
glib-compile-schemas "$EXT/$ORIG/schemas"
sed -i 's/"settings-schema": "[^"]*"/"settings-schema": "org.gnome.shell"/' "$EXT/$ORIG/metadata.json"
restore_fail_keep "F3 declared id only resolves in global schemas"
new_env; seed "['a@x', '$FORK']" "['$ORIG']"
rm -rf "$EXT/$ORIG/schemas"; mkdir "$EXT/$ORIG/schemas"
cat >"$EXT/$ORIG/schemas/org.example.reloc.gschema.xml" <<'X'
<schemalist><schema id="org.example.reloc"><key name="k" type="b"><default>true</default></key></schema></schemalist>
X
glib-compile-schemas "$EXT/$ORIG/schemas"
sed -i 's/"settings-schema": "[^"]*"/"settings-schema": "org.example.reloc"/' "$EXT/$ORIG/metadata.json"
restore_fail_keep "F3 relocatable schema (no fixed path)"
# F4: restore ownership across all locations
new_env; seed "['a@x', '$ORIG']" "[]"
mkdir "$EXT/$FORK"; echo '{"uuid":"'$FORK'","name":7,"description":"d","shell-version":["50"],"url":"'$FORKURL'"}' >"$EXT/$FORK/metadata.json"
mkdir -p "$SYS/gnome-shell/extensions/$FORK"; echo '{"uuid":"'$FORK'","name":"sys","description":"d","shell-version":["50"],"url":"https://example.com/foreign"}' >"$SYS/gnome-shell/extensions/$FORK/metadata.json"
restore_fail_keep "F4 owned (broken) user copy + foreign system copy"
rm -rf "$EXT/$FORK"
restore_fail_keep "F4 foreign system copy only"
rm -rf "$SYS/gnome-shell/extensions/$FORK"
mkdir "$EXT/$FORK"; echo '{"uuid":"'$FORK'","name":7,"description":"d","shell-version":["50"],"url":"'$FORKURL'"}' >"$EXT/$FORK/metadata.json"
inst --restore-original >"$T/out" 2>&1; rc=$?
check "F4: owned user copy alone is accepted" test $rc -eq 0
# F5: XDG_DATA_DIRS entries are not glob-expanded
new_env; seed "['a@x', '$ORIG']" "[]"; before=$(lists)
mkdir -p "$T/d[a]ta/gnome-shell/extensions/$FORK" "$T/data2"; mkdir -p "$T/data/gnome-shell/extensions"
echo '{"uuid":"'$FORK'","name":"sys","description":"d","shell-version":["50"],"url":"https://example.com/foreign"}' >"$T/d[a]ta/gnome-shell/extensions/$FORK/metadata.json"
XDG_DATA_DIRS="$T/d[a]ta:/usr/share" inst >"$T/out" 2>&1; rc=$?
check "F5: foreign copy in a dir named d[a]ta refused (rc=$rc)" test $rc -ne 0
check "F5: nothing installed, lists unchanged" bash -c "test ! -e '$EXT/$FORK' && test '$(lists)' = '$before'"
XDG_DATA_DIRS="$T/d[a]ta:/usr/share" inst --restore-original >"$T/out" 2>&1; rc=$?
check "F5: restore refuses the same case" test $rc -ne 0
# F6: allow-extension-installation off
new_env; seed "['a@x', '$ORIG']" "[]"; before=$(lists)
gsettings set org.gnome.shell allow-extension-installation false
mv "$EXT/$ORIG" "$SYS/gnome-shell/extensions/$ORIG"
inst >"$T/out" 2>&1; rc=$?
check "F6: install refused while the user dir is ignored (rc=$rc: $(grep -m1 error "$T/out" | cut -c1-60))" test $rc -ne 0
check "F6: nothing installed, lists unchanged" bash -c "test ! -e '$EXT/$FORK' && test '$(lists)' = '$before'"
cp -a "$SYS/gnome-shell/extensions/$ORIG" "$T/orig.bak"
inst --restore-original >"$T/out" 2>&1; rc=$?
check "F6: restore accepts a valid SYSTEM original" bash -c "test $rc -eq 0 && grep -q 'original OK: $SYS' '$T/out'"
new_env; seed "['a@x', '$FORK']" "['$ORIG']"; before=$(lists)
gsettings set org.gnome.shell allow-extension-installation false
restore_fail_keep "F6 original only in the (ignored) user dir"
# F7: pack-only without schema sources
new_env
mkfake; rm "$S/fakerepo/schemas/"*.xml
"$S/fakerepo/tools/install.sh" --pack-only "$T/pk" >"$T/out" 2>&1; rc=$?
check "F7: pack-only without schema XML fails (rc=$rc: $(grep -m1 error "$T/out" | cut -c1-80 | sed "s#$S#<s>#g"))" test $rc -ne 0
check "F7: no zip published" bash -c "! ls $T/pk/*.zip 2>/dev/null"
"$S/fakerepo/tools/install.sh" --extensions-dir "$EXT" >"$T/out" 2>&1; rc=$?
check "F7: install without schema XML fails too, nothing installed" bash -c "test $rc -ne 0 && test ! -e '$EXT/$FORK'"
# ordering/interruption of the new checks: policy+ownership checks run before staging, so a refusal leaves no stage dir
check "F7: no stage dir after refusals" bash -c "! ls -d $EXT/.* 2>/dev/null | grep -q stage"

echo "=== 11. review round 2 regressions"
FAKE=$S/fakerepo/tools/install.sh
# G1: restore checks the user copy even when allow-extension-installation is off
new_env; seed "['a@x', '$FORK']" "['$ORIG']"
gsettings set org.gnome.shell allow-extension-installation false
mv "$EXT/$ORIG" "$SYS/gnome-shell/extensions/$ORIG"
mkdir "$EXT/$FORK"; echo '{"uuid":"'$FORK'","name":"x","description":"d","shell-version":["50"],"url":"https://example.com/foreign"}' >"$EXT/$FORK/metadata.json"
restore_fail_keep "G1 foreign user copy, policy off, valid system original"
rm -rf "$EXT/$FORK"; mkdir "$EXT/$FORK"; echo '{"uuid":"'$FORK'","name":"x","description":"d","shell-version":["50"],"url":"'$FORKURL'"}' >"$EXT/$FORK/metadata.json"
inst --restore-original >"$T/out" 2>&1; rc=$?
check "G1: owned user copy, policy off: restore still works" test $rc -eq 0
# G2: newline inside a system data dir path
new_env; seed "['a@x', '$ORIG']" "[]"; before=$(lists)
NL=$'\n'; NLDIR="$T/nl${NL}sys"; mkdir -p "$NLDIR/gnome-shell/extensions/$FORK"
echo '{"uuid":"'$FORK'","name":"sys","description":"d","shell-version":["50"],"url":"https://example.com/foreign"}' >"$NLDIR/gnome-shell/extensions/$FORK/metadata.json"
XDG_DATA_DIRS="$NLDIR:/usr/share" inst >"$T/out" 2>&1; rc=$?
check "G2: foreign copy under a newline-containing data dir refused (rc=$rc)" test $rc -ne 0
check "G2: nothing installed, lists unchanged" bash -c "test ! -e '$EXT/$FORK' && test '$(lists)' = '$before'"
XDG_DATA_DIRS="$NLDIR:/usr/share" inst --restore-original >"$T/out" 2>&1; rc=$?
check "G2: restore refuses the same" test $rc -ne 0
XDG_DATA_DIRS="/usr/share:$T/none" inst >"$T/out" 2>&1; rc=$?
check "G2: normal XDG_DATA_DIRS (trailing/missing dirs) still installs" test $rc -eq 0
# G3: symlinked payload dir must not redirect writes
new_env; mkfake; before=$(lists)
rm -rf "$S/fakerepo/schemas"; ln -s "$EXT/$ORIG/schemas" "$S/fakerepo/schemas"
h0=$(tree_hash "$EXT/$ORIG"); m0=$(stat -c %Y "$EXT/$ORIG/schemas/gschemas.compiled")
"$FAKE" --pack-only "$T/pk" >"$T/out" 2>&1; rc=$?
check "G3: pack-only with symlinked schemas/ refused (rc=$rc: $(grep -m1 error "$T/out" | cut -c1-70))" test $rc -ne 0
check "G3: throwaway original untouched (hash + mtime)" bash -c "test '$h0' = '$(tree_hash "$EXT/$ORIG")' && test '$m0' = '$(stat -c %Y "$EXT/$ORIG/schemas/gschemas.compiled")'"
"$FAKE" --extensions-dir "$EXT" >"$T/out" 2>&1; rc=$?
check "G3: install refused too, nothing installed, original untouched" bash -c "test $rc -ne 0 && test ! -e '$EXT/$FORK' && test '$h0' = '$(tree_hash "$EXT/$ORIG")'"
mkfake; ln -s /etc/hostname "$S/fakerepo/locale-link"
"$FAKE" --pack-only "$T/pk" >"$T/out" 2>&1; rc=$?
check "G3: a symlink anywhere in the payload refused" test $rc -ne 0
# G4: pack-only target path is a directory
new_env; mkfake
mkdir -p "$T/pk2/$FORK.shell-extension.zip"; echo keep >"$T/pk2/$FORK.shell-extension.zip/bundle.zip"
"$FAKE" --pack-only "$T/pk2" >"$T/out" 2>&1; rc=$?
check "G4: directory at the zip path refused (rc=$rc)" test $rc -ne 0
check "G4: the unrelated bundle.zip inside it is intact" bash -c "test \"\$(cat '$T/pk2/$FORK.shell-extension.zip/bundle.zip')\" = keep"
"$INSTALL" --pack-only "$T/pk3" >/dev/null 2>&1; "$INSTALL" --pack-only "$T/pk3" >"$T/out" 2>&1; rc=$?
check "G4: repacking over an existing zip file still works" test $rc -eq 0
# G5: control characters in metadata values
new_env; seed "['a@x', '$FORK']" "['$ORIG']"; before=$(lists)
mkfake; python3 - "$S/fakerepo/metadata.json" <<'E2'
import json,sys
p=sys.argv[1]
m=json.load(open(p)); m['uuid']=m['uuid']+'\n'; json.dump(m,open(p,'w'))
E2
"$FAKE" --pack-only "$T/pk" >"$T/out" 2>&1; rc=$?
check "G5: uuid with trailing newline: pack-only refused (rc=$rc: $(grep -m1 error "$T/out" | cut -c1-70))" test $rc -ne 0
"$FAKE" --extensions-dir "$EXT" --restore-original >"$T/out" 2>&1; rc=$?
check "G5: uuid with trailing newline: restore refused, lists unchanged" bash -c "test $rc -ne 0 && test '$(lists)' = '$before'"
"$FAKE" --extensions-dir "$EXT" >"$T/out" 2>&1; rc=$?
check "G5: uuid with trailing newline: install refused" bash -c "test $rc -ne 0 && test ! -e '$EXT/$FORK'"
# G6: schema id must be an exact non-empty string in both metadata files
for val in 7 '""' null '"org.gnome.shell.extensions.vitals-plus\n"'; do
    new_env; seed "['a@x', '$ORIG']" "[]"; before=$(lists); mkfake
    python3 - "$S/fakerepo/metadata.json" "$val" <<'E2'
import json,sys
p=sys.argv[1]
m=json.load(open(p)); m['settings-schema']=json.loads(sys.argv[2]); json.dump(m,open(p,'w'))
E2
    "$FAKE" --extensions-dir "$EXT" >"$T/out" 2>&1; rc=$?
    check "G6: fork settings-schema=$val: install refused ($(grep -m1 error "$T/out" | cut -c1-60)), original still selected" bash -c "test $rc -ne 0 && test ! -e '$EXT/$FORK' && test '$(lists)' = '$before'"
    "$FAKE" --pack-only "$T/pk" >"$T/out" 2>&1; rc=$?
    check "G6: fork settings-schema=$val: pack-only refused" test $rc -ne 0
done
for val in '"org.gnome.shell.extensions.vitals-plus\n"' 7; do
    new_env; seed "['a@x', '$FORK']" "['$ORIG']"
    python3 - "$EXT/$ORIG/metadata.json" "$val" <<'E2'
import json,sys
p=sys.argv[1]; m=json.load(open(p)); m['settings-schema']=json.loads(sys.argv[2]); json.dump(m,open(p,'w'))
E2
    restore_fail_keep "G6 original settings-schema=$val"
done

echo "=== 12. review round 3 regressions"
foreign_meta() { # FILE: metadata of an unrelated extension under the fork's uuid
    echo '{"uuid":"'$FORK'","name":"x","description":"d","shell-version":["50"],"url":"https://example.com/foreign"}' >"$1"
}
# H1: publication must not replace or delete a foreign copy that appears after the ownership check
new_env; seed "['a@x', '$ORIG']" "[]"; before=$(lists)
TEST_RACE=empty TEST_TARGET=$EXT/$FORK PATH=$RACE:$PATH inst >"$T/out" 2>&1; rc=$?
check "H1 first install, empty dir appears at the target: refused (rc=$rc: $(grep -m1 error "$T/out" | cut -c1-80 | sed "s#$S#<s>#g"))" test $rc -ne 0
check "H1 empty dir: still there and still empty" bash -c "test -d '$EXT/$FORK' && test -z \"\$(ls -A '$EXT/$FORK')\""
check "H1 empty dir: lists unchanged, no stage dir left" bash -c "test '$(lists)' = '$before' && ! ls -d $EXT/.$FORK.stage.* 2>/dev/null"
new_env; seed "['a@x', '$ORIG']" "[]"; before=$(lists); foreign_meta "$T/foreign.json"
TEST_RACE=foreign TEST_TARGET=$EXT/$FORK TEST_FOREIGN_META=$T/foreign.json PATH=$RACE:$PATH inst >"$T/out" 2>&1; rc=$?
check "H1 first install, foreign copy appears at the target: refused (rc=$rc)" test $rc -ne 0
check "H1 foreign copy intact, lists unchanged" bash -c "grep -q example.com/foreign '$EXT/$FORK/metadata.json' && test \"\$(cat '$EXT/$FORK/extension.js')\" = foreign && test '$(lists)' = '$before'"
check "H1 no stage dir left" bash -c "! ls -d $EXT/.$FORK.stage.* 2>/dev/null"
new_env; seed "['a@x', '$ORIG']" "[]"; foreign_meta "$T/foreign.json"
inst >/dev/null 2>&1; before=$(lists)
TEST_RACE=foreign TEST_TARGET=$EXT/$FORK TEST_FOREIGN_META=$T/foreign.json PATH=$RACE:$PATH inst >"$T/out" 2>&1; rc=$?
check "H1 reinstall, target swapped for a foreign copy: refused (rc=$rc: $(grep -m1 error "$T/out" | cut -c1-90 | sed "s#$S#<s>#g"))" test $rc -ne 0
check "H1 swapped: foreign copy exchanged back to the target, intact" bash -c "grep -q example.com/foreign '$EXT/$FORK/metadata.json' && test \"\$(cat '$EXT/$FORK/extension.js')\" = foreign"
check "H1 swapped: lists unchanged, no stage dir left" bash -c "test '$(lists)' = '$before' && ! ls -d $EXT/.$FORK.stage.* 2>/dev/null"
# ... and if exchanging back fails, the foreign copy is kept and named
new_env; seed "['a@x', '$ORIG']" "[]"; foreign_meta "$T/foreign.json"
inst >/dev/null 2>&1; before=$(lists)
mkdir -p "$T/mvstub"; cat >"$T/mvstub/mv" <<E
#!/bin/bash
# the second exchange (putting the foreign copy back) fails
for a in "\$@"; do
    if [[ \$a == --exchange ]]; then
        n=\$(( \$(cat "$T/mvcount" 2>/dev/null || echo 0) + 1 )); echo \$n >"$T/mvcount"
        ((n < 2)) || { echo 'stub: exchange refused' >&2; exit 1; }
    fi
done
exec $REAL_MV "\$@"
E
chmod +x "$T/mvstub/mv"
TEST_RACE=foreign TEST_TARGET=$EXT/$FORK TEST_FOREIGN_META=$T/foreign.json PATH=$T/mvstub:$RACE:$PATH inst >"$T/out" 2>&1; rc=$?
kept=$(sed -n 's/.*it is now at \(.*\.stage\.[A-Za-z0-9]*\);.*/\1/p' "$T/out" | head -1)
check "H1 exchange back fails: refused (rc=$rc), the error names where the foreign copy is" bash -c "test $rc -ne 0 && test -n '$kept'"
check "H1 exchange back fails: foreign copy kept there, intact" bash -c "grep -q example.com/foreign '$kept/metadata.json' && test \"\$(cat '$kept/extension.js')\" = foreign"
check "H1 exchange back fails: lists unchanged" test "$(lists)" = "$before"
# H2: newlines in paths
new_env; seed "['a@x', '$ORIG']" "[]"; before=$(lists)
mkdir "$T/ext2"
"$INSTALL" --extensions-dir "$T/ext2"$'\n' >"$T/out" 2>&1; rc=$?
check "H2 --extensions-dir ending in a newline: refused (rc=$rc: $(grep -m1 error "$T/out" | cut -c1-80))" test $rc -ne 0
check "H2 nothing installed in the sibling without the newline, lists unchanged" bash -c "test -z \"\$(ls -A '$T/ext2')\" && test '$(lists)' = '$before'"
mkdir "$T/real"$'\n'; ln -s "$T/real"$'\n' "$T/extlink"
"$INSTALL" --extensions-dir "$T/extlink" >"$T/out" 2>&1; rc=$?
check "H2 --extensions-dir resolving to a path ending in a newline: refused (rc=$rc)" test $rc -ne 0
check "H2 symlinked: nothing installed anywhere, lists unchanged" bash -c "test -z \"\$(ls -A '$T/real'$'\n')\" && test ! -e '$T/real/$FORK' && test '$(lists)' = '$before'"
mkdir -p "$T/sys2/gnome-shell" "$T/sysreal"$'\n'"/$FORK" "$T/sysreal/$FORK"
foreign_meta "$T/sysreal"$'\n'"/$FORK/metadata.json"
ln -s "$T/sysreal"$'\n' "$T/sys2/gnome-shell/extensions"
XDG_DATA_DIRS="$T/sys2:/usr/share" inst >"$T/out" 2>&1; rc=$?
check "H2 system extensions dir resolving to a path ending in a newline: install refused (rc=$rc: $(grep -m1 error "$T/out" | cut -c1-80))" test $rc -ne 0
check "H2 system: nothing installed, lists unchanged" bash -c "test ! -e '$EXT/$FORK' && test '$(lists)' = '$before'"
XDG_DATA_DIRS="$T/sys2:/usr/share" inst --restore-original >"$T/out" 2>&1; rc=$?
check "H2 system: restore refused too, lists unchanged" bash -c "test $rc -ne 0 && test '$(lists)' = '$before'"
# H3: NaN / Infinity in metadata (GJS JSON.parse rejects them)
for c in NaN Infinity -Infinity; do
    new_env; seed "['a@x', '$FORK']" "['$ORIG']"
    python3 - "$EXT/$ORIG/metadata.json" "$c" <<'E2'
import json,sys
p=sys.argv[1]; m=json.load(open(p)); m['version']='@C@'; open(p,'w').write(json.dumps(m).replace('"@C@"', sys.argv[2]))
E2
    grep -q "\"version\": $c" "$EXT/$ORIG/metadata.json" || bad "H3 setup: no $c in metadata"
    restore_fail_keep "H3 original with \"version\": $c"
done
new_env; seed "['a@x', '$ORIG']" "[]"; before=$(lists)
mkdir "$EXT/$FORK"; echo '{"uuid":"'$FORK'","name":"x","description":"d","shell-version":["50"],"url":"'$FORKURL'","version": NaN}' >"$EXT/$FORK/metadata.json"
h1=$(tree_hash "$EXT/$FORK")
inst >"$T/out" 2>&1; rc=$?
check "H3 install: user copy with uuid+url but \"version\": NaN is not taken as this fork (rc=$rc: $(grep -m1 error "$T/out" | cut -c1-80 | sed "s#$S#<s>#g"))" test $rc -ne 0
check "H3 install: that copy untouched, lists unchanged" bash -c "test '$h1' = '$(tree_hash "$EXT/$FORK")' && test '$(lists)' = '$before'"
restore_fail_keep "H3 restore ownership: user copy with \"version\": NaN"
# H4: build output inside the checkout stays out of the bundle
new_env; mkfake
"$FAKE" --pack-only "$S/fakerepo/dist" >/dev/null 2>&1 && "$FAKE" --pack-only "$S/fakerepo/dist" >"$T/out" 2>&1; rc=$?
check "H4 repack into dist/ inside the checkout: ok (rc=$rc)" test $rc -eq 0
check "H4 the second zip holds no zip and no dist/" bash -c "! unzip -Z1 '$S/fakerepo/dist/$FORK.shell-extension.zip' | grep -E '\\.zip\$|^dist/'"
"$FAKE" --pack-only "$S/fakerepo" >/dev/null 2>&1 && "$FAKE" --pack-only "$S/fakerepo" >/dev/null 2>&1; rc=$?
check "H4 repack into the checkout root: the zip holds no zip" bash -c "test $rc -eq 0 && ! unzip -Z1 '$S/fakerepo/$FORK.shell-extension.zip' | grep -E '\\.zip\$'"
seed "['a@x', '$ORIG']" "[]"
"$FAKE" --extensions-dir "$EXT" >"$T/out" 2>&1; rc=$?
check "H4 install from that checkout: ok, no zip or dist/ installed" bash -c "test $rc -eq 0 && test ! -e '$EXT/$FORK/dist' && ! find '$EXT/$FORK' -name '*.zip' | grep -q ."

echo "=== 13. fix round 1 regressions"
fork_b_meta() { echo '{"uuid":"'$FORK'","name":"B","description":"d","shell-version":["50"],"url":"https://example.com/b"}' >"$1"; }
stage_with() { # TEXT: the stage dirs whose extension.js holds TEXT
    local d; for d in "$EXT/.$FORK.stage."*; do [[ -f $d/extension.js && $(cat "$d/extension.js") == "$1" ]] && echo "$d"; done
}
# K1: an interruption or a failing mv right after the exchange never deletes the unverified displaced copy
for mode in term fail; do
    new_env; seed "['a@x', '$ORIG']" "[]"; foreign_meta "$T/foreign.json"
    inst >/dev/null 2>&1; before=$(lists)
    TEST_MV=$mode TEST_MV_COUNT=$T/mvcount TEST_RACE=foreign TEST_TARGET=$EXT/$FORK TEST_FOREIGN_META=$T/foreign.json \
        PATH=$RACE:$PATH inst >"$T/out" 2>&1; rc=$?
    kept=$(stage_with foreign)
    check "K1 $mode after the exchange: exit non-zero (rc=$rc)" test $rc -ne 0
    check "K1 $mode: the displaced foreign copy is kept ($(basename "${kept:-none}"))" bash -c "test -n '$kept' && grep -q example.com/foreign '$kept/metadata.json'"
    check "K1 $mode: the output names it, lists unchanged" bash -c "test -n '$kept' && grep -qF '$kept' '$T/out' && test '$(lists)' = '$before'"
done
check "K1 fail: does not claim the previous copy is untouched" bash -c "! grep -q 'previous copy untouched' '$T/out'"
# K2: a second foreign copy B that appears at the target before the rollback is kept, not deleted
new_env; seed "['a@x', '$ORIG']" "[]"; foreign_meta "$T/foreign.json"; fork_b_meta "$T/b.json"
inst >/dev/null 2>&1; before=$(lists)
TEST_MV=swap-b TEST_MV_COUNT=$T/mvcount TEST_B_META=$T/b.json TEST_RACE=foreign TEST_TARGET=$EXT/$FORK TEST_FOREIGN_META=$T/foreign.json \
    PATH=$RACE:$PATH inst >"$T/out" 2>&1; rc=$?
kept=$(stage_with B)
check "K2 rollback with B at the target: exit non-zero (rc=$rc: $(grep -m1 error "$T/out" | cut -c1-80 | sed "s#$S#<s>#g"))" test $rc -ne 0
check "K2 the first foreign copy is back at the target" bash -c "test \"\$(cat '$EXT/$FORK/extension.js')\" = foreign"
check "K2 B is kept at a stage dir and named in the output ($(basename "${kept:-none}"))" bash -c "test -n '$kept' && grep -q example.com/b '$kept/metadata.json' && grep -qF '$kept' '$T/out'"
check "K2 lists unchanged" test "$(lists)" = "$before"
# K3: a plain reinstall still removes the replaced copy and its stage dir
new_env; seed "['a@x', '$ORIG']" "[]"
inst >/dev/null 2>&1; echo old >"$EXT/$FORK/marker.txt"
inst >"$T/out" 2>&1; rc=$?
check "K3 reinstall: ok, old copy gone, no stage dir, no 'kept' note" bash -c "test $rc -eq 0 && test ! -e '$EXT/$FORK/marker.txt' && ! ls -d $EXT/.$FORK.stage.* 2>/dev/null && ! grep -q 'note: kept' '$T/out'"
# K4: system dirs are resolved under the lock, not before the build
new_env; seed "['a@x', '$ORIG']" "[]"; before=$(lists)
mkdir -p "$T/sysL/gnome-shell" "$T/clean" "$T/foreignsys/$FORK"; foreign_meta "$T/foreignsys/$FORK/metadata.json"
ln -s "$T/clean" "$T/sysL/gnome-shell/extensions"
TEST_RACE=retarget TEST_LINK=$T/sysL/gnome-shell/extensions TEST_LINK_TO=$T/foreignsys XDG_DATA_DIRS="$T/sysL:/usr/share" \
    PATH=$RACE:$PATH inst >"$T/out" 2>&1; rc=$?
check "K4 system symlink retargeted to a foreign copy during the build: refused (rc=$rc: $(grep -m1 error "$T/out" | cut -c1-70 | sed "s#$S#<s>#g"))" test $rc -ne 0
check "K4 build: nothing installed, lists unchanged" bash -c "test ! -e '$EXT/$FORK' && test '$(lists)' = '$before'"
new_env; seed "['a@x', '$FORK']" "['$ORIG']"; before=$(lists)
mkdir -p "$T/sysL/gnome-shell" "$T/empty"; mv "$EXT/$ORIG" "$T/withorig"; mkdir "$T/withorig2"; mv "$T/withorig" "$T/withorig2/$ORIG"
ln -s "$T/withorig2" "$T/sysL/gnome-shell/extensions"
TEST_RACE=retarget-lock TEST_LINK=$T/sysL/gnome-shell/extensions TEST_LINK_TO=$T/empty XDG_DATA_DIRS="$T/sysL:/usr/share" \
    PATH=$RACE:$PATH inst --restore-original >"$T/out" 2>&1; rc=$?
check "K4 system symlink retargeted away from the original while taking the lock: restore refused (rc=$rc)" test $rc -ne 0
check "K4 lock: lists unchanged" test "$(lists)" = "$before"
ln -sfn "$T/withorig2" "$T/sysL/gnome-shell/extensions"
XDG_DATA_DIRS="$T/sysL:/usr/share" PATH=$RACE:$PATH inst --restore-original >"$T/out" 2>&1; rc=$?
check "K4 control: the same setup without the retarget restores (stubs pass through)" test $rc -eq 0

echo "=== 14. fix round 2 regressions"
# L1: the user extensions dir is resolved under the lock. XDG_DATA_HOME is a symlink retargeted while the
# lock is taken; the default extensions dir (no --extensions-dir) must follow the new target.
datahome() { # XDG_DATA_HOME -> $T/dataA; $T/dataA and $T/dataB each have a gnome-shell/extensions dir
    mkdir -p "$T/dataA/gnome-shell/extensions" "$T/dataB/gnome-shell/extensions"
    ln -sfn "$T/dataA" "$T/dataL"
    export XDG_DATA_HOME=$T/dataL
    [[ $XDG_DATA_HOME == "$S"/* ]] || { echo "ENV GUARD FAILED"; exit 99; }
}
new_env; datahome; seed "['a@x', '$ORIG']" "[]"
fixture "$REAL_ORIG" "$T/dataB/gnome-shell/extensions/$ORIG"
guard; TEST_RACE=retarget-lock TEST_LINK=$T/dataL TEST_LINK_TO=$T/dataB PATH=$RACE:$PATH "$INSTALL" >"$T/out" 2>&1; rc=$?
check "L1 install, XDG_DATA_HOME retargeted while taking the lock: ok (rc=$rc)" test $rc -eq 0
check "L1 install: published into the new target, not the old one" bash -c "test -f '$T/dataB/gnome-shell/extensions/$FORK/extension.js' && test ! -e '$T/dataA/gnome-shell/extensions/$FORK'"
check "L1 install: no stage dir left in either" bash -c "! ls -d $T/data[AB]/gnome-shell/extensions/.$FORK.stage.* 2>/dev/null"
new_env; datahome; seed "['a@x', '$FORK']" "['$ORIG']"; before=$(lists)
fixture "$REAL_ORIG" "$T/dataA/gnome-shell/extensions/$ORIG"
guard; TEST_RACE=retarget-lock TEST_LINK=$T/dataL TEST_LINK_TO=$T/dataB PATH=$RACE:$PATH "$INSTALL" --restore-original >"$T/out" 2>&1; rc=$?
check "L1 restore, XDG_DATA_HOME retargeted away from the original while taking the lock: refused (rc=$rc)" bash -c "test $rc -ne 0 && ! grep -q 'original OK' '$T/out'"
check "L1 restore: lists unchanged" test "$(lists)" = "$before"
ln -sfn "$T/dataA" "$T/dataL"
guard; PATH=$RACE:$PATH "$INSTALL" --restore-original >"$T/out" 2>&1; rc=$?
check "L1 control: without the retarget the same restore succeeds from the old target" bash -c "test $rc -eq 0 && grep -q 'original OK: $T/dataA/' '$T/out'"

echo "=== 15. --migrate-settings"
kf() { echo "$XDG_CONFIG_HOME/glib-2.0/settings/keyfile"; }
group() { # GROUP: its key=value lines in the keyfile, sorted (empty if absent)
    guard; python3 -I - "$(kf)" "$1" <<'E'
import configparser, sys
c = configparser.RawConfigParser(strict=False, delimiters=('=',)); c.optionxform = str
c.read(sys.argv[1], encoding='utf-8')
if c.has_section(sys.argv[2]):
    for k, v in sorted(c.items(sys.argv[2])): print(f'{k}={v}')
E
}
kfset() { # GROUP KEY VALUE: one raw value in the keyfile (for keys no schema at hand describes)
    guard; python3 -I - "$(kf)" "$@" <<'E'
import configparser, sys
p, g, k, v = sys.argv[1:5]
c = configparser.RawConfigParser(strict=False, delimiters=('=',)); c.optionxform = str
c.read(p, encoding='utf-8')
if not c.has_section(g): c.add_section(g)
c.set(g, k, v)
with open(p, 'w', encoding='utf-8') as f: c.write(f, space_around_delimiters=False)
E
}
# Values at the old path, written through the original's own schema (and raw for a previous-uuid key and a stray key).
seed_old() {
    guard
    gsettings --schemadir "$EXT/$ORIG/schemas" set org.gnome.shell.extensions.vitals update-time 9
    gsettings --schemadir "$EXT/$ORIG/schemas" set org.gnome.shell.extensions.vitals hot-sensors "['_memory_usage_']"
    gsettings --schemadir "$EXT/$ORIG/schemas" set org.gnome.shell.extensions.vitals network-public-ip-provider 0
    kfset "$OLDG" memory-notify true
    kfset "$OLDG" not-a-vitals-plus-key 42
}
MIGRATED=$(printf '%s\n' "hot-sensors=['_memory_usage_']" memory-notify=true network-public-ip-provider=0 update-time=9)
prev_copy() { # DIR URL: a copy under the previous uuid whose metadata carries URL
    mkdir -p "$1/$PREV"
    echo '{"uuid":"'$PREV'","name":"Vitals (fork)","description":"d","shell-version":["50"],"url":"'$2'"}' >"$1/$PREV/metadata.json"
    echo '// previous' >"$1/$PREV/extension.js"
}
snap() { echo "lists=$(lists) old=$(group "$OLDG" | sha256sum) new=$(group "$NEWG" | sha256sum)"; }

new_env; seed "['a@x', '$PREV']" "[]"; prev_copy "$EXT" "$PREVURL"; seed_old
old0=$(group "$OLDG"); hp=$(tree_hash "$EXT/$PREV")
inst --migrate-settings >"$T/out" 2>&1; rc=$?
check "M1 migrate: exit 0 (rc=$rc: $(grep -m1 error "$T/out" | cut -c1-90))" test $rc -eq 0
check "M1 migrate: the new path holds exactly the old values of Vitals Plus keys ($(group "$NEWG" | tr '\n' ' '))" test "$(group "$NEWG")" = "$MIGRATED"
check "M1 migrate: the old path is unchanged" test "$(group "$OLDG")" = "$old0"
check "M1 migrate: a key the new schema lacks is not copied" bash -c "! grep -q not-a-vitals-plus-key <<<'$(group "$NEWG")'"
check "M1 migrate: verified from a separate process" grep -q 'verified from a separate process: 4 value' "$T/out"
check "M1 migrate: then switched: $(lists)" test "$(lists)" = "['a@x', '$FORK'] | ['$ORIG', '$PREV']"
check "M1 migrate: previous uuid deselected, its folder untouched" test "$hp" = "$(tree_hash "$EXT/$PREV")"
s1=$(snap)
inst --migrate-settings >"$T/out" 2>&1; rc=$?
check "M2 repeat after a verified copy: exit 0, skips the copy" bash -c "test $rc -eq 0 && grep -q '^skip: ' '$T/out' && ! grep -q '^copied ' '$T/out'"
check "M2 repeat: both paths and the lists unchanged" test "$(snap)" = "$s1"

new_env; seed "['a@x', '$ORIG']" "[]"; seed_old; kfset "$NEWG" update-time 3; old0=$(group "$OLDG")
inst --migrate-settings >"$T/out" 2>&1; rc=$?
check "M3 the new path already holds a value: copy skipped with a message (rc=$rc)" bash -c "test $rc -eq 0 && grep -q '^skip: .*update-time' '$T/out'"
check "M3 the install goes on: $(lists)" test "$(lists)" = "['a@x', '$FORK'] | ['$ORIG']"
check "M3 the new path keeps only its own value" test "$(group "$NEWG")" = update-time=3
check "M3 the old path is unchanged" test "$(group "$OLDG")" = "$old0"

new_env; seed "['a@x', '$ORIG']" "[]"; seed_old; k0=$(sha256sum <"$(kf)"); hx=$(tree_hash "$EXT")
inst --migrate-settings --dry-run >"$T/out" 2>&1; rc=$?
check "M4 dry-run with the flag: exit 0, lists the values it would copy" bash -c "test $rc -eq 0 && grep -q '^    update-time 9$' '$T/out' && grep -q '^    memory-notify true$' '$T/out' && ! grep -q not-a-vitals-plus-key '$T/out'"
check "M4 dry-run writes nothing (settings file bytes, ext dir)" bash -c "test '$k0' = \"\$(sha256sum <'$(kf)')\" && test '$hx' = '$(tree_hash "$EXT")'"

new_env; seed "['a@x', '$ORIG']" "[]"; seed_old
inst >"$T/out" 2>&1; rc=$?
check "M5 without the flag: one hint line names --migrate-settings, nothing copied" bash -c "test $rc -eq 0 && test \$(grep -c -- '--migrate-settings' '$T/out') -eq 1 && test -z '$(group "$NEWG")'"
new_env; seed "['a@x', '$ORIG']" "[]"
inst >"$T/out" 2>&1; rc=$?
check "M5 no hint when the old path holds nothing" bash -c "test $rc -eq 0 && ! grep -q -- '--migrate-settings' '$T/out'"
inst --restore-original --migrate-settings >"$T/out" 2>&1; rc=$?
check "M5 --restore-original with --migrate-settings is refused" test $rc -ne 0

# A failed apply, and a write the backend kept only in the writer's cache: stop before the selection changes.
for fault in apply-lost persist-fail; do
    new_env; seed "['a@x', '$PREV']" "[]"; prev_copy "$EXT" "$PREVURL"; seed_old; s0=$(snap)
    TEST_FAULT=$fault PATH=$STUBS:$PATH inst --migrate-settings >"$T/out" 2>&1; rc=$?
    chmod 755 "$XDG_CONFIG_HOME/glib-2.0/settings"
    check "M6 $fault: exit non-zero (rc=$rc: $(grep -m1 '^error' "$T/out" | cut -c1-110 | sed "s#$S#<s>#g"))" test $rc -ne 0
    check "M6 $fault: caught by the separate-process check, says what was done" bash -c "grep -q 'separate process' '$T/out' && grep -q 'already done: bundle published' '$T/out'"
    check "M6 $fault: previous uuid still selected, both paths unchanged" test "$(snap)" = "$s0"
done

new_env; seed "['a@x', '$ORIG']" "[]"; seed_old; old0=$(group "$OLDG")
TEST_FAULT=migrate-race PATH=$STUBS:$PATH inst --migrate-settings >"$T/out" 2>&1; rc=$?
check "M7 a value written between the first and the last emptiness check: copy skipped (rc=$rc)" bash -c "test $rc -eq 0 && grep -q 'a value appeared' '$T/out' && ! grep -q '^copied ' '$T/out'"
check "M7 that value survives alone" test "$(group "$NEWG")" = update-time=7
check "M7 the old path is unchanged" test "$(group "$OLDG")" = "$old0"
# The verification compares with what the copy set, not with the old path read again: a lost apply followed by a
# reset of the old path must still fail, and a reset of the old path after a good copy must not.
new_env; seed "['a@x', '$PREV']" "[]"; prev_copy "$EXT" "$PREVURL"; seed_old; before=$(lists)
TEST_FAULT=apply-lost,old-reset PATH=$STUBS:$PATH inst --migrate-settings >"$T/out" 2>&1; rc=$?
check "M8 lost apply, old path reset before the verification: exit non-zero (rc=$rc)" bash -c "test $rc -ne 0 && grep -q 'other values than the copy set' '$T/out'"
check "M8 lost apply: the old path was reset by the fault, the new path holds nothing" bash -c "test '$(group "$OLDG")' = not-a-vitals-plus-key=42 && test -z '$(group "$NEWG")'"
check "M8 lost apply: the previous uuid is still selected" test "$(lists)" = "$before"
new_env; seed "['a@x', '$PREV']" "[]"; prev_copy "$EXT" "$PREVURL"; seed_old
TEST_FAULT=old-reset PATH=$STUBS:$PATH inst --migrate-settings >"$T/out" 2>&1; rc=$?
check "M8 good copy, old path reset before the verification: still verified (rc=$rc)" bash -c "test $rc -eq 0 && grep -q 'verified from a separate process: 4 value' '$T/out'"
check "M8 good copy: the old path was reset by the fault" test "$(group "$OLDG")" = not-a-vitals-plus-key=42
check "M8 good copy: the new path holds the copied values" test "$(group "$NEWG")" = "$MIGRATED"
check "M8 good copy: switched: $(lists)" test "$(lists)" = "['a@x', '$FORK'] | ['$ORIG', '$PREV']"

echo "=== 16. the keyfile settings file must parse in full before any write"
# A line that is not a key file line, and a NUL byte (GKeyFile accepts it and drops the rest of that line), each
# before another application's settings that a rewrite would lose.
for bad in line nul; do
    new_env; seed "['a@x', '$PREV']" "['$ORIG']"; prev_copy "$EXT" "$PREVURL"; seed_old
    if [[ $bad == line ]]; then
        printf 'this line is not a key file line\n[org/gnome/desktop/interface]\nclock-format='"'"'12h'"'"'\n' >>"$(kf)"
    else
        printf '[org/example/app]\nnote='"'"'before\0after'"'"'\n[org/example/other]\nk=1\n' >>"$(kf)"
        grep -qaP '\x00' "$(kf)" || bad "K1 setup: no NUL in the fixture"
    fi
    k0=$(sha256sum <"$(kf)")
    for args in "--migrate-settings" "" "--restore-original"; do
        # shellcheck disable=SC2086
        inst $args >"$T/out" 2>&1; rc=$?
        check "K1 $bad, '${args:-install}': refused (rc=$rc: $(grep -m1 '^error' "$T/out" | cut -c1-80 | sed "s#$S#<s>#g"))" bash -c "test $rc -ne 0 && grep -q 'does not parse in full' '$T/out'"
        check "K1 $bad, '${args:-install}': settings file bytes untouched, nothing installed" bash -c "test '$k0' = \"\$(sha256sum <'$(kf)')\" && test ! -e '$EXT/$FORK'"
    done
done
new_env; seed "['a@x', '$ORIG']" "[]"; chmod 000 "$(kf)"
inst >"$T/out" 2>&1; rc=$?
chmod 600 "$(kf)"
check "K2 unreadable keyfile: refused, nothing installed (rc=$rc)" bash -c "test $rc -ne 0 && test ! -e '$EXT/$FORK'"
check "K2 lists unchanged: $(lists)" test "$(lists)" = "['a@x', '$ORIG'] | @as []"

echo "=== 17. previous uuid ($PREV)"
new_env; seed "['a@x', '$PREV', '$ORIG']" "['q@r']"; prev_copy "$EXT" "$PREVURL"; prev_copy "$SYS/gnome-shell/extensions" "$PREVURL"
hp=$(tree_hash "$EXT/$PREV"); hs=$(tree_hash "$SYS/gnome-shell/extensions/$PREV")
inst >"$T/out" 2>&1; rc=$?
check "P1 install exit 0 (rc=$rc)" test $rc -eq 0
check "P1 install deselects the previous uuid in the same transaction: $(lists)" test "$(lists)" = "['a@x', '$FORK'] | ['q@r', '$ORIG', '$PREV']"
check "P1 its user and system folders untouched" bash -c "test '$hp' = '$(tree_hash "$EXT/$PREV")' && test '$hs' = '$(tree_hash "$SYS/gnome-shell/extensions/$PREV")'"
for where in user system; do
    new_env; seed "['a@x', '$PREV']" "[]"; seed_old
    if [[ $where == user ]]; then d=$EXT; else d=$SYS/gnome-shell/extensions; fi
    prev_copy "$d" https://example.com/other; hp=$(tree_hash "$d/$PREV"); s0=$(snap)
    inst --migrate-settings >"$T/out" 2>&1; rc=$?
    check "P2 $where copy under the previous uuid with another url: refused (rc=$rc: $(grep -m1 '^error' "$T/out" | cut -c1-70 | sed "s#$S#<s>#g"))" test $rc -ne 0
    check "P2 $where: folder untouched, nothing installed" bash -c "test '$hp' = '$(tree_hash "$d/$PREV")' && test ! -e '$EXT/$FORK'"
    check "P2 $where: lists and both settings paths unchanged" test "$(snap)" = "$s0"
    inst --restore-original >"$T/out" 2>&1; rc=$?
    check "P2 $where: restore refused too (rc=$rc), folder untouched" bash -c "test $rc -ne 0 && test '$hp' = '$(tree_hash "$d/$PREV")'"
    check "P2 $where: restore changed no list or settings path" test "$(snap)" = "$s0"
done
new_env; seed "['a@x', '$PREV']" "['$ORIG']"; prev_copy "$EXT" "$PREVURL"; seed_old
hp=$(tree_hash "$EXT/$PREV"); ho=$(tree_hash "$EXT/$ORIG"); old0=$(group "$OLDG")
inst --restore-original >"$T/out" 2>&1; rc=$?
check "P3 restore exit 0 (rc=$rc)" test $rc -eq 0
check "P3 restore from the previous uuid, Vitals Plus absent: only the original selected: $(lists)" test "$(lists)" = "['a@x', '$ORIG'] | ['$FORK', '$PREV']"
check "P3 both settings paths unchanged, no folder modified, nothing installed" bash -c "test '$(group "$OLDG")' = '$old0' && test -z '$(group "$NEWG")' && test '$hp' = '$(tree_hash "$EXT/$PREV")' && test '$ho' = '$(tree_hash "$EXT/$ORIG")' && test ! -e '$EXT/$FORK'"
# A foreign copy that appears under the previous uuid only after the first ownership check (while staging).
new_env; seed "['a@x', '$PREV']" "[]"; seed_old; s0=$(snap)
echo '{"uuid":"'$PREV'","name":"x","description":"d","shell-version":["50"],"url":"https://example.com/foreign"}' >"$T/prevforeign.json"
TEST_RACE=foreign TEST_TARGET=$EXT/$PREV TEST_FOREIGN_META=$T/prevforeign.json PATH=$RACE:$PATH inst --migrate-settings >"$T/out" 2>&1; rc=$?
check "P4 foreign previous-uuid copy appearing late: caught right before the switch (rc=$rc)" bash -c "test $rc -ne 0 && grep -q 'is not the previous uuid' '$T/out'"
check "P4 the message names what was already done" bash -c "grep -q 'already done: bundle published at .*; settings copied from /org/gnome/shell/extensions/vitals/' '$T/out'"
check "P4 lists unchanged: $(lists)" test "$(lists)" = "['a@x', '$PREV'] | @as []"
check "P4 the foreign copy intact" test "$(cat "$EXT/$PREV/extension.js")" = foreign
# With the foreign copy gone, a repeat with the flag finds the verified copy, skips it and switches.
rm -rf "$EXT/$PREV"; o1=$(group "$OLDG")
inst --migrate-settings >"$T/out" 2>&1; rc=$?
check "P5 repeat after a verified copy whose switch was refused: exit 0, copy skipped (rc=$rc)" bash -c "test $rc -eq 0 && grep -q '^skip: ' '$T/out' && ! grep -q '^copied ' '$T/out'"
check "P5 neither path rewritten: the old path as before, the new one as the first run copied it" bash -c "test \"\$1\" = \"\$2\" && test \"\$3\" = \"\$4\"" _ "$(group "$OLDG")" "$o1" "$(group "$NEWG")" "$MIGRATED"
check "P5 switched now: $(lists)" test "$(lists)" = "['a@x', '$FORK'] | ['$ORIG', '$PREV']"
# An installed previous copy absent from both lists (a session mode could enable it) still goes to disabled-extensions.
for where in user system; do
    new_env; seed "['a@x', '$ORIG']" "['q@r']"
    if [[ $where == user ]]; then d=$EXT; else d=$SYS/gnome-shell/extensions; fi
    prev_copy "$d" "$PREVURL"
    inst >"$T/out" 2>&1; rc=$?
    check "P6 install, $where previous copy in neither list: exit 0 (rc=$rc)" test $rc -eq 0
    check "P6 install, $where: the previous uuid is disabled: $(lists)" test "$(lists)" = "['a@x', '$FORK'] | ['q@r', '$ORIG', '$PREV']"
done
new_env; seed "['a@x', '$FORK']" "['q@r']"; prev_copy "$EXT" "$PREVURL"
inst --restore-original >"$T/out" 2>&1; rc=$?
check "P6 restore, previous copy in neither list: exit 0 (rc=$rc)" test $rc -eq 0
check "P6 restore: the previous uuid is disabled: $(lists)" test "$(lists)" = "['a@x', '$ORIG'] | ['q@r', '$FORK', '$PREV']"
# An extensions dir symlink retargeted after the first checks (onto a dir with a foreign previous copy) is refused
# by the late check: lists unchanged, the output says what was already done.
retarget_setup() { # system dir $T/sysL/gnome-shell/extensions -> $T/clean; $T/foreignsys holds a foreign previous copy
    mkdir -p "$T/sysL/gnome-shell" "$T/clean" "$T/foreignsys"
    ln -s "$T/clean" "$T/sysL/gnome-shell/extensions"
    prev_copy "$T/foreignsys" https://example.com/foreign
}
new_env; seed "['a@x', '$PREV']" "[]"; retarget_setup; before=$(lists)
TEST_RACE=retarget-stage TEST_LINK=$T/sysL/gnome-shell/extensions TEST_LINK_TO=$T/foreignsys XDG_DATA_DIRS="$T/sysL:/usr/share" \
    PATH=$RACE:$PATH inst >"$T/out" 2>&1; rc=$?
check "P7 install, system dir retargeted after the first checks: refused (rc=$rc)" bash -c "test $rc -ne 0 && grep -q 'resolves elsewhere' '$T/out' && grep -q 'already done: bundle published' '$T/out'"
check "P7 install, system dir: lists unchanged" test "$(lists)" = "$before"
new_env; datahome; seed "['a@x', '$PREV']" "[]"; before=$(lists)
guard; TEST_RACE=retarget-stage TEST_LINK=$T/dataL TEST_LINK_TO=$T/dataB PATH=$RACE:$PATH "$INSTALL" >"$T/out" 2>&1; rc=$?
check "P7 install, user dir retargeted after the first checks: refused (rc=$rc)" bash -c "test $rc -ne 0 && grep -q 'resolves elsewhere' '$T/out' && grep -q 'already done: bundle published at $T/dataA/' '$T/out'"
check "P7 install, user dir: lists unchanged" test "$(lists)" = "$before"
new_env; seed "['a@x', '$PREV']" "['$ORIG']"; retarget_setup; before=$(lists)
TEST_RACE=retarget-version TEST_LINK=$T/sysL/gnome-shell/extensions TEST_LINK_TO=$T/foreignsys XDG_DATA_DIRS="$T/sysL:/usr/share" \
    PATH=$RACE:$PATH inst --restore-original >"$T/out" 2>&1; rc=$?
check "P7 restore, system dir retargeted after the first checks: refused (rc=$rc)" bash -c "test $rc -ne 0 && grep -q 'resolves elsewhere' '$T/out'"
check "P7 restore: lists unchanged" test "$(lists)" = "$before"
ln -sfn "$T/clean" "$T/sysL/gnome-shell/extensions"
XDG_DATA_DIRS="$T/sysL:/usr/share" PATH=$RACE:$PATH inst --restore-original >"$T/out" 2>&1; rc=$?
check "P7 control: the same restore without the retarget succeeds (stubs pass through)" test $rc -eq 0

echo "=== 18. the selection is verified from a separate process"
# The backend keeps the selection write in the writer's cache only: the writer's own read-back passes, the
# separate-process check must not. Install and restore, starting with the previous uuid selected.
for args in "" "--restore-original"; do
    new_env; seed "['a@x', '$PREV']" "[]"; prev_copy "$EXT" "$PREVURL"; before=$(lists)
    # shellcheck disable=SC2086
    TEST_FAULT=persist-fail PATH=$STUBS:$PATH inst $args >"$T/out" 2>&1; rc=$?
    chmod 755 "$XDG_CONFIG_HOME/glib-2.0/settings"
    check "V1 ${args:-install}: exit non-zero (rc=$rc), although the writer read back OK" bash -c "test $rc -ne 0 && grep -q 'read back OK' '$T/out' && grep -q 'a separate process reads other lists' '$T/out'"
    check "V1 ${args:-install}: both lists unchanged as a separate process sees them" test "$(lists)" = "$before"
done

echo
echo "RESULT: $PASS passed, $FAIL failed"
if ((FAIL == 0)); then
    rm -rf -- "$S"
else
    echo "work dir kept: $S"
fi
((FAIL == 0))
