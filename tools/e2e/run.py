#!/usr/bin/env python3
"""Headless GNOME Shell end-to-end check for Vitals memory notifications.

Host driver: stages the extension into a fresh private work dir and runs the whole test in a
bubblewrap sandbox inside a transient systemd user service (vitals-e2e-<token>.service), which
owns the sandbox's lifetime and teardown. See tools/e2e/README.md.

Stages (same file): host driver (default), `--stage pid1` (sandbox PID 1), `--stage session`
(inside dbus-run-session: settings, Shell, probe, steps a-f).
"""

import argparse
import hashlib
import json
import os
import pwd
import secrets
import select
import signal
import stat
import subprocess
import sys
import tempfile
import time
import traceback

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import checks  # noqa: E402

PROBE_UUID = 'vitals-e2e-probe@localhost'
SYSTEM_BUS = 'unix:path=/run/e2e/system_bus_socket'
SESSION_BUS_PREFIX = 'unix:path=/run/e2e/session_bus_socket'
COLORS = ['0 0 1 0', '2 1 1 0', '3 1 0 0']
SESSION_SERVICES = {
    'ca.desrt.dconf': '/usr/libexec/dconf-service',
    'org.gnome.Shell.Extensions': '/usr/bin/gjs -m /usr/share/gnome-shell/org.gnome.Shell.Extensions',
}
# Top-level entries of the release zip that are not shipped (see .github/workflows/main.yml).
ZIP_EXCLUDE_TOP = {'README.md', 'howtouse.gif', 'AGENTS.md', 'tools', 'vitals-plus.zip'}
WORK_LAYOUT = ['cache', 'config', 'data', 'home', 'out', 'services', 'session.conf', 'state',
               'state.json', 'system.conf']


class Interrupted(Exception):
    pass


# ================================================================ shared helpers

class Rows:
    def __init__(self):
        self.rows = []

    def add(self, name, ok, detail=''):
        self.rows.append({'name': name, 'ok': bool(ok), 'detail': str(detail)})
        return ok

    def extend(self, rows):
        self.rows.extend(rows)

    def all_ok(self):
        return bool(self.rows) and all(r['ok'] for r in self.rows)


def write_json_atomic(path, data):
    tmp = f'{path}.tmp'
    with open(tmp, 'w') as f:
        json.dump(data, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def scan_marker(token):
    """Processes whose readable environ carries this run's marker: ([(pid, comm)], unreadable)."""
    needle = f'VITALS_E2E_MARKER={token}'.encode()
    hits, unreadable = [], 0
    for entry in os.listdir('/proc'):
        if not entry.isdigit():
            continue
        try:
            with open(f'/proc/{entry}/environ', 'rb') as f:
                data = f.read()
        except OSError:
            unreadable += 1
            continue
        if needle in data.split(b'\0'):
            try:
                with open(f'/proc/{entry}/comm') as f:
                    comm = f.read().strip()
            except OSError:
                comm = '?'
            hits.append((int(entry), comm))
    return hits, unreadable


def unit_state(unit, timeout=15, runner=subprocess.run):
    r = runner(['systemctl', '--user', 'is-active', f'{unit}.service'],
               capture_output=True, text=True, timeout=timeout)
    # An unreachable manager prints nothing: that must not read as an ended unit.
    return r.stdout.strip() or f'error (rc {r.returncode}: {r.stderr.strip()})'


# ================================================================ host driver

def inside(path, root):
    """Both already realpath'd."""
    return os.path.commonpath([path, root]) == root


def dconf_state(paths):
    out = {}
    for path in paths:
        try:
            st = os.stat(path)
            with open(path, 'rb') as f:
                digest = hashlib.sha256(f.read()).hexdigest()
            out[path] = {'sha256': digest, 'mtime_ns': st.st_mtime_ns}
        except FileNotFoundError:
            out[path] = 'absent'
    return out


def dconf_leaks(paths):
    """Real dconf dbs whose bytes hold the probe uuid: the sandbox writes it into enabled-extensions,
    so finding it means a test setting reached the real db (GVDB stores strings verbatim)."""
    leaks = []
    for path in paths:
        try:
            with open(path, 'rb') as f:
                if PROBE_UUID.encode() in f.read():
                    leaks.append(path)
        except FileNotFoundError:
            pass
    return leaks


class StageError(Exception):
    pass


class EvidenceError(Exception):
    pass


EVIDENCE_MAX = 64 * 1024 * 1024
NOFOLLOW_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
EXCL_WRITE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC


def checked_component(value, what):
    """A metadata value used as a directory name must be exactly one path component."""
    if not isinstance(value, str) or value in ('', '.', '..') or '/' in value or '\0' in value:
        raise StageError(f'{what} {value!r} is not a single path component')
    return value


def read_regular(path, dir_fd=None, limit=EVIDENCE_MAX):
    """Bytes of a regular file, opened without following a symlink and without blocking on a FIFO.
    None when absent; EvidenceError for a link, a non-regular file or one over `limit` bytes."""
    try:
        fd = os.open(path, NOFOLLOW_READ, dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise EvidenceError(f'{path}: refused ({e.strerror})') from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise EvidenceError(f'{path}: not a regular file')
        chunks, total = [], 0
        while chunk := os.read(fd, 1 << 20):
            total += len(chunk)
            if total > limit:
                raise EvidenceError(f'{path}: larger than {limit} bytes')
            chunks.append(chunk)
        return b''.join(chunks)
    finally:
        os.close(fd)


def write_new(path, data, dir_fd=None, mode=0o644):
    """Create a new file (never through an existing name or link) and write `data` (bytes)."""
    fd = os.open(path, EXCL_WRITE, mode, dir_fd=dir_fd)
    with os.fdopen(fd, 'wb') as f:
        f.write(data)


def write_report(dir_fd, name, obj):
    """JSON report in the pinned dir: created exclusively under a random name, then renamed onto `name`
    (a rename replaces a link or file there; it never writes through it)."""
    tmp = f'.{name}.{secrets.token_hex(8)}.tmp'
    write_new(tmp, json.dumps(obj, indent=1).encode(), dir_fd=dir_fd)
    os.rename(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)


DIR_OPEN = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def open_dir(name, dir_fd=None):
    """A directory fd that never resolves a symlink in its last component (ELOOP/ENOTDIR -> StageError)."""
    try:
        return os.open(name, DIR_OPEN, dir_fd=dir_fd)
    except OSError as e:
        raise StageError(f'{name}: not a plain directory ({e.strerror})') from None


def stage_tree(src_fd, dest, domain, rel='', on_dir=None):
    """Copy the release zip's file set from the directory open as `src_fd` into the new dir `dest`.

    The walk never resolves a pathname: each child directory is opened relative to its parent's fd with
    O_DIRECTORY|O_NOFOLLOW and each file is read relative to its directory's fd, so a directory swapped for a
    symlink mid-walk is refused instead of followed. Symlinks and non-regular files are refused too.
    Returns [(rel path of a <domain>.po, its bytes)] for msgfmt. Under locale/ no .po, .pot or .mo is copied: the
    caller compiles every <domain>.mo from its .po, as the release workflow does, so a committed .mo is never what
    runs. `on_dir(name)` is a self-test hook run between checking a directory entry and opening it."""
    os.mkdir(dest, 0o755)
    pos = []
    for name in sorted(os.listdir(src_fd)):
        relpath = os.path.join(rel, name)
        top = rel.split(os.sep)[0] if rel else name
        if name.startswith('.') or name == '__pycache__' or (not rel and name in ZIP_EXCLUDE_TOP):
            continue
        st = os.stat(name, dir_fd=src_fd, follow_symlinks=False)
        if stat.S_ISLNK(st.st_mode):
            raise StageError(f'refusing symlink in the staged source tree: {relpath}')
        if top == 'locale' and (name.endswith('.po') or name.endswith('.pot') or name.endswith('.mo')):
            if name == f'{domain}.po' and stat.S_ISREG(st.st_mode):
                pos.append((relpath, read_regular(name, dir_fd=src_fd)))
            continue
        if relpath == os.path.join('schemas', 'gschemas.compiled'):
            continue
        if stat.S_ISDIR(st.st_mode):
            if on_dir:
                on_dir(relpath)
            child_fd = open_dir(name, dir_fd=src_fd)
            try:
                pos += stage_tree(child_fd, os.path.join(dest, name), domain, relpath, on_dir)
            finally:
                os.close(child_fd)
        elif stat.S_ISREG(st.st_mode):
            data = read_regular(name, dir_fd=src_fd)
            if data is None:
                raise StageError(f'{relpath} vanished while staging')
            write_new(os.path.join(dest, name), data, mode=stat.S_IMODE(st.st_mode))
        else:
            raise StageError(f'refusing non-regular file in the staged source tree: {relpath}')
    return pos


def stage_extension(src_fd, ext_root, uuid, domain):
    """Stage the source dir open as src_fd as ext_root/<uuid> (uuid and gettext domain already single
    components), compile each <domain>.mo from its .po and the schemas there. Returns the number of catalogs."""
    dest = os.path.join(ext_root, uuid)
    if os.path.dirname(dest) != ext_root:
        raise StageError(f'staging dir {dest} is not directly under {ext_root}')
    pos = stage_tree(src_fd, dest, domain)
    for relpath, data in pos:
        mo_dir = os.path.join(dest, os.path.dirname(relpath))
        os.makedirs(mo_dir, exist_ok=True)
        mo = os.path.join(mo_dir, f'{domain}.mo')
        # msgfmt reads the already-checked bytes from stdin, never the source path
        subprocess.run(['msgfmt', '-o', mo, '-'], input=data, check=True, capture_output=True, timeout=60)
        if not os.path.isfile(mo):
            raise StageError(f'msgfmt wrote no {os.path.relpath(mo, dest)}')
    subprocess.run(['glib-compile-schemas', '--strict', os.path.join(dest, 'schemas')], check=True,
                   capture_output=True, text=True, timeout=60)
    if os.path.realpath(os.path.dirname(dest)) != os.path.realpath(ext_root):
        raise StageError(f'staging dir {dest} resolved outside {ext_root}')
    return len(pos)


def bus_config(kind, listen, servicedir):
    service = f'  <servicedir>{servicedir}</servicedir>\n' if servicedir else ''
    return f'''<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>{kind}</type>
  <listen>{listen}</listen>
  <auth>EXTERNAL</auth>
{service}  <policy context="default">
    <allow user="*"/>
    <allow own="*"/>
    <allow send_destination="*" eavesdrop="true"/>
    <allow receive_sender="*"/>
    <allow eavesdrop="true"/>
  </policy>
</busconfig>
'''


def bwrap_argv(checkout, child, uid, env):
    argv = ['/usr/bin/bwrap',
            '--die-with-parent', '--as-pid-1', '--unshare-pid', '--unshare-ipc', '--unshare-net',
            '--unshare-uts', '--new-session', '--clearenv',
            '--ro-bind', '/usr', '/usr', '--ro-bind', '/etc', '/etc',
            '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/sbin', '/sbin',
            '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
            '--proc', '/proc', '--dev', '/dev',
            '--tmpfs', '/tmp', '--tmpfs', '/run', '--tmpfs', '/var', '--tmpfs', '/home',
            '--symlink', '../run', '/var/run',
            '--ro-bind', checkout, '/src',
            '--bind', child, '/work',
            '--perms', '0700', '--dir', f'/run/user/{uid}',
            '--perms', '0700', '--dir', '/run/e2e',
            '--chdir', '/work']
    for key, value in env.items():
        argv += ['--setenv', key, value]
    return argv + ['/usr/bin/python3', '-I', '-B', '/src/tools/e2e/run.py', '--stage', 'pid1']


def teardown(unit, proc, forced, log, bound=30, runner=subprocess.run, clock=time.monotonic, sleep=time.sleep):
    """Wait (bounded) until the launcher (systemd-run) has exited and the unit is inactive/unknown.

    Each round checks first, then SIGKILLs the unit's cgroup by name (the only thing the driver ever signals)
    when the run was forced, or when the launcher is gone but the unit is not: a transient unit outlives a
    launcher that died. A kill that lands before systemd-run has registered the unit fails ("not loaded") and
    the launcher can still start it, so an inactive state counts only once the launcher is done. Every
    systemctl call is limited to the time left; its errors stay inside the loop. Returns
    (confirmed, state, rounds), with the last error in `state` when unconfirmed."""
    end = clock() + bound
    rounds, last, error = 0, None, None

    def left():
        return max(0.5, min(10.0, end - clock()))

    while True:
        rounds += 1
        launcher_done = proc is None or proc.poll() is not None
        try:
            state, error = unit_state(unit, timeout=left(), runner=runner), None
        except (subprocess.SubprocessError, OSError) as e:
            state, error = 'unqueried', f'is-active: {type(e).__name__}: {e}'
        if launcher_done and error is None and state in ('inactive', 'unknown'):
            return True, state, rounds
        if forced or launcher_done:
            try:
                r = runner(['systemctl', '--user', 'kill', '--signal=SIGKILL', f'{unit}.service'],
                           capture_output=True, text=True, timeout=left())
                outcome = (r.returncode, r.stderr.strip())
            except (subprocess.SubprocessError, OSError) as e:
                outcome = ('error', f'{type(e).__name__}: {e}')
                error = f'kill: {outcome[1]}'
            if outcome != last:
                why = forced or f'launcher exited ({proc.returncode if proc else None}) but the unit is {state}'
                log(f'teardown round {rounds} ({why}): systemctl --user kill --signal=SIGKILL {unit}.service '
                    f'-> rc {outcome[0]} {outcome[1]}')
                last = outcome
        if clock() >= end:
            return (False, f'{state}, launcher {"exited" if launcher_done else "still running"}'
                    + (f', last error {error}' if error else ''), rounds)
        sleep(0.3)


def host_main(args):
    checkout = os.path.dirname(os.path.dirname(HERE))
    source = os.path.realpath(args.source_dir) if args.source_dir else checkout
    home = pwd.getpwuid(os.getuid()).pw_dir
    rows = Rows()

    def log(msg):
        print(f'[e2e] {msg}', flush=True)

    failures = checks.self_test() + host_self_test()
    rows.add('self-test (scanner, attribution, rules, host I/O)', not failures,
             '; '.join(failures) or 'all synthetic cases ok')
    if failures:
        return finish(rows, None, None, keep=True, log=log)

    # Work dir: a fresh private child under the parent; only the child is staged, bound and removed.
    parent = os.path.realpath(args.workdir or tempfile.gettempdir())
    forbidden = {os.path.join(home, '.config'), os.path.join(home, '.local'), checkout, source}
    for env_key in ('XDG_CONFIG_HOME', 'XDG_DATA_HOME'):
        if os.environ.get(env_key):
            forbidden.add(os.path.realpath(os.environ[env_key]))
    bad = [f for f in forbidden if inside(parent, f)]
    if bad:
        print(f'[e2e] refusing work parent {parent}: inside {bad[0]}', file=sys.stderr)
        return 2
    work = make_work_dir(parent)
    child = work.path
    out = os.path.join(child, 'out')
    out_fd = None  # the output dir, pinned before anything runs in the sandbox

    dconf_paths = sorted({os.path.join(home, '.config', 'dconf', 'user'),
                          os.path.join(os.path.realpath(os.environ.get('XDG_CONFIG_HOME') or
                                                        os.path.join(home, '.config')), 'dconf', 'user')})
    dconf_before = dconf_state(dconf_paths)

    token = secrets.token_hex(16)
    unit = f'vitals-e2e-{token}'
    uid = os.getuid()

    try:
        for name in ('cache', 'config', 'data', 'home', 'out', 'services', 'state'):
            os.mkdir(os.path.join(child, name), 0o700)
        out_fd = open_dir('out', dir_fd=work.fd)
        src_fd = open_dir(source)  # the selected source tree, pinned for the whole walk
        raw_meta = read_regular('metadata.json', dir_fd=src_fd)
        if raw_meta is None:
            raise StageError(f'no metadata.json in {source}')
        meta = json.loads(raw_meta)
        uuid = checked_component(meta.get('uuid'), 'metadata uuid')
        domain = checked_component(meta.get('gettext-domain'), 'metadata gettext-domain')
        ext_name, schema_id = meta.get('name'), meta.get('settings-schema')
        if not (isinstance(ext_name, str) and ext_name and isinstance(schema_id, str) and schema_id):
            raise StageError('metadata name / settings-schema missing or not strings')
        if uuid == PROBE_UUID:
            raise StageError('metadata uuid equals the probe uuid')
        ext_root = os.path.join(child, 'data', 'gnome-shell', 'extensions')
        os.makedirs(ext_root)
        try:
            catalogs = stage_extension(src_fd, ext_root, uuid, domain)
        finally:
            os.close(src_fd)
        probe_dest = os.path.join(ext_root, PROBE_UUID)
        os.mkdir(probe_dest)
        for name in ('metadata.json', 'extension.js'):
            write_new(os.path.join(probe_dest, name), read_regular(os.path.join(HERE, 'probe', name)))
        with open(os.path.join(child, 'system.conf'), 'w') as f:
            f.write(bus_config('system', SYSTEM_BUS, None))
        with open(os.path.join(child, 'session.conf'), 'w') as f:
            f.write(bus_config('session', SESSION_BUS_PREFIX, '/work/services'))
        # Only these two are activatable on the private session bus: dconf-service (settings) and
        # the Shell's extensions service, which gnome-extensions talks to.
        for name, exe in SESSION_SERVICES.items():
            with open(os.path.join(child, 'services', f'{name}.service'), 'w') as f:
                f.write(f'[D-BUS Service]\nName={name}\nExec={exe}\n')
        state = {
            'marker': token, 'uuid': uuid, 'name': ext_name, 'schema_id': schema_id,
            'probe_uuid': PROBE_UUID, 'host_home': home, 'uid': uid, 'manifest': sorted(WORK_LAYOUT),
            'debug_hang': args.debug_hang,
        }
        write_json_atomic(os.path.join(child, 'state.json'), state)
        listing = sorted(os.listdir(child))
        if listing != sorted(WORK_LAYOUT):
            raise RuntimeError(f'work child layout {listing} != {sorted(WORK_LAYOUT)}')
        rows.add('stage (zip file set, .mo, schemas --strict, probe)', True,
                 f'uuid {uuid}, name {ext_name!r}, {catalogs} {domain}.mo compiled from .po')
    except Exception as e:  # noqa: BLE001
        rows.add('stage (zip file set, .mo, schemas --strict, probe)', False, f'{type(e).__name__}: {e}')
        return finish(rows, work, out_fd, keep=True, log=log)

    write_report(out_fd, 'run-info.json', {'token': token, 'unit': unit, 'driver_pid': os.getpid()})
    log(f'output dir: {out}')
    log(f'unit: {unit}.service')

    env = {
        'HOME': '/work/home', 'XDG_CONFIG_HOME': '/work/config', 'XDG_DATA_HOME': '/work/data',
        'XDG_CACHE_HOME': '/work/cache', 'XDG_STATE_HOME': '/work/state',
        'XDG_RUNTIME_DIR': f'/run/user/{uid}', 'XDG_DATA_DIRS': '/usr/local/share:/usr/share',
        'XDG_CONFIG_DIRS': '/etc/xdg', 'PATH': '/usr/local/bin:/usr/bin', 'LANG': 'C.UTF-8',
        'USER': pwd.getpwuid(uid).pw_name, 'LOGNAME': pwd.getpwuid(uid).pw_name,
        'DBUS_SYSTEM_BUS_ADDRESS': SYSTEM_BUS, 'NO_AT_BRIDGE': '1',
        'VITALS_E2E_MARKER': token, 'VITALS_E2E_PROBE_LOG': '/work/out/probe.jsonl',
        'VITALS_E2E_UUID': uuid, 'VITALS_E2E_SCHEMA_ID': schema_id,
        'VITALS_E2E_SCHEMA_DIR': f'/work/data/gnome-shell/extensions/{uuid}/schemas',
        'VITALS_E2E_HOST_HOME': home,
    }
    cmd = ['systemd-run', '--user', f'--unit={unit}', '--collect', '--pipe', '--wait',
           '-p', 'KillMode=control-group', '-p', f'RuntimeMaxSec={args.runtime_max}', '-p', 'TimeoutStopSec=5',
           f'--setenv=VITALS_E2E_MARKER={token}', '--'] + bwrap_argv(checkout, child, uid, env)
    if args.debug_delay_launch:
        # Test mode: systemd-run (exec'd, same pid) registers the unit only after the delay.
        cmd = ['/bin/sh', '-c', 'sleep "$0"; exec "$@"', str(args.debug_delay_launch)] + cmd

    def on_signal(signum, frame):
        raise Interrupted(signal.Signals(signum).name)

    for signum in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, on_signal)

    mid_scan = None
    forced = None
    proc = None
    blocked = {signal.SIGINT, signal.SIGTERM, signal.SIGHUP}
    sandbox_log = os.fdopen(os.open('sandbox.log', EXCL_WRITE, 0o600, dir_fd=out_fd), 'wb')
    try:
        # No signal may land between fork and the assignment, or the launcher's handle would be lost;
        # a pending one is delivered right after the unblock, with `proc` set.
        signal.pthread_sigmask(signal.SIG_BLOCK, blocked)
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=sandbox_log, stderr=subprocess.STDOUT,
                                    start_new_session=True, close_fds=True,
                                    preexec_fn=lambda: signal.pthread_sigmask(signal.SIG_UNBLOCK, blocked))
        finally:
            signal.pthread_sigmask(signal.SIG_UNBLOCK, blocked)
        if args.debug_print_pid:
            log(f'systemd-run pid {proc.pid}')
        if args.debug_cancel_after_popen:
            raise Interrupted('debug: cancelled right after starting systemd-run')
        deadline = time.monotonic() + args.deadline
        while True:
            try:
                proc.wait(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                pass
            if mid_scan is None and probe_ready(out_fd):
                time.sleep(0.5)
                mid_scan = scan_marker(token)
                log(f'mid-run marker scan: {len(mid_scan[0])} marked processes')
            if time.monotonic() > deadline:
                forced = f'driver deadline {args.deadline}s'
                break
    except (KeyboardInterrupt, Interrupted) as e:
        forced = f'interrupted ({type(e).__name__} {e})'
    except Exception as e:  # noqa: BLE001
        forced = f'driver error {type(e).__name__}: {e}'
        traceback.print_exc()
    finally:
        for signum in blocked:
            signal.signal(signum, signal.SIG_IGN)
        if not forced and (proc is None or proc.poll() is None):
            forced = 'launcher not finished at teardown'
        if forced:
            log(f'forced teardown: {forced}')
        try:
            confirmed, ended, rounds = teardown(unit, proc, forced, log)
        except Exception as e:  # noqa: BLE001  (teardown handles systemctl errors; this is a last resort)
            confirmed, ended, rounds = False, f'teardown raised {type(e).__name__}: {e}', 0
        run_exit = proc.returncode if proc is not None else None
        sandbox_log.close()

    # Cleanup verification first: it must not depend on anything the sandbox wrote.
    rows.add('sandbox run completed: no forced teardown, systemd-run exit 0', forced is None and run_exit == 0,
             forced or f'systemd-run exit {run_exit}')
    rows.add('unit ended and launcher exited (cleanup confirmed)', confirmed,
             f'{unit}.service: {ended} after {rounds} round(s)' if confirmed
             else f'UNCONFIRMED after 30s: {unit}.service: {ended}')
    if mid_scan is None:
        rows.add('mid-run marker scan saw the sandbox', False, 'probe never became ready; scan not taken')
    else:
        comms = sorted({c for _, c in mid_scan[0]})
        rows.add('mid-run marker scan saw the sandbox', 'gnome-shell' in comms,
                 f'{len(mid_scan[0])} marked: {comms}; {mid_scan[1]} environs unreadable')
    hits, unreadable = scan_marker(token)
    end = time.monotonic() + 5
    while hits and time.monotonic() < end:
        time.sleep(0.25)
        hits, unreadable = scan_marker(token)
    rows.add('no marked process left', not hits, f'{hits}; {unreadable} environs unreadable' if hits
             else f'0 marked; {unreadable} environs unreadable')

    dconf_after = dconf_state(dconf_paths)
    leaks = dconf_leaks(dconf_paths)
    rows.add('real dconf db unchanged (sha256, mtime)', dconf_before == dconf_after,
             json.dumps(dconf_after) if dconf_before == dconf_after else
             f'before {dconf_before} after {dconf_after}; the probe uuid is '
             f'{"PRESENT" if leaks else "absent"} in it, so a write by the live session is '
             f'{"ruled out" if leaks else "possible"}: check, then re-run')
    rows.add('real dconf db holds no test setting (probe uuid)', not leaks,
             f'found in {leaks}' if leaks else 'absent')

    evidence_rows(rows, out_fd, token, uuid, ext_name, home)
    return finish(rows, work, out_fd, keep=args.keep, log=log)


def evidence_rows(rows, out_fd, token, uuid, ext_name, home):
    """Rows from the files the sandbox wrote. They are untrusted: read through the pinned dir without
    following links, and any malformed piece becomes a failed row instead of an exception."""
    def section(label, fn):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            rows.add(label, False, f'malformed or unsafe evidence: {type(e).__name__}: {e}')

    def text(name):
        data = read_regular(name, dir_fd=out_fd)
        return None if data is None else data.decode('utf-8', errors='replace')

    def pid1():
        data = text('pid1.json')
        if data is None:
            rows.add('isolation: sandbox PID 1 checks', False, 'pid1.json missing')
            return
        doc = json.loads(data)
        problems, listing = doc['problems'], doc['listing']
        if not (isinstance(problems, list) and all(isinstance(p, str) for p in problems) and isinstance(listing, list)):
            raise EvidenceError('pid1.json fields have the wrong types')
        rows.add('isolation: sandbox PID 1 checks', not problems,
                 '; '.join(problems) or f'/work = {listing}, no host bus socket, no real home')

    def inner():
        data = text('results.json')
        if data is None:
            rows.add('sandbox results', False, 'results.json missing (stage did not finish)')
            return
        doc = json.loads(data)
        items = doc['rows']
        if not (isinstance(items, list) and items and all(
                isinstance(r, dict) and isinstance(r.get('name'), str) and isinstance(r.get('ok'), bool)
                and isinstance(r.get('detail'), str) for r in items)):
            raise EvidenceError('results.json rows are empty or have the wrong shape')
        rows.extend([{'name': r['name'], 'ok': r['ok'], 'detail': r['detail']} for r in items])

    def probe():
        data = text('probe.jsonl')
        if data is None:
            events, problems = [], ['probe log missing']
        else:
            events, problems = checks.parse_probe_text(data, final=True)
        problems = problems + checks.global_problems(events, ext_name, token, final=True)
        rows.add('host re-check: probe log rules', not problems, '; '.join(problems[:5]) or f'{len(events)} lines')
        env_problems = checks.env_problems(events, {'system_bus': SYSTEM_BUS, 'session_bus_prefix': SESSION_BUS_PREFIX,
                                                    'host_home': home})
        rows.add('host re-check: Shell env = private buses', not env_problems, '; '.join(env_problems) or 'ok')

    def shell_log():
        data = text('shell.log')
        if data is None:
            rows.add('shell log: no errors attributed to Vitals or the probe', False, 'shell.log missing')
            return
        found = checks.scan_log(data, checks.log_needles([uuid, PROBE_UUID], ext_name))
        rows.add('shell log: no errors attributed to Vitals or the probe', not found,
                 ' | '.join(' / '.join(entry) for entry in found)[:600] or f'{len(data.splitlines())} lines scanned')

    section('isolation: sandbox PID 1 checks', pid1)
    section('sandbox results', inner)
    section('host re-check: probe log rules', probe)
    section('shell log: no errors attributed to Vitals or the probe', shell_log)


def probe_ready(out_fd):
    try:
        data = read_regular('probe.jsonl', dir_fd=out_fd)
    except EvidenceError:
        return False
    return data is not None and b'"ev":"ready"' in data


class WorkDir:
    """The fresh work dir: created relative to a pinned parent fd and itself held open by fd."""

    def __init__(self, parent_fd, name, fd, path):
        self.parent_fd, self.name, self.fd, self.path = parent_fd, name, fd, path
        self.st = os.fstat(fd)

    def same(self, st):
        return stat.S_ISDIR(st.st_mode) and (st.st_dev, st.st_ino) == (self.st.st_dev, self.st.st_ino)

    def close(self):
        os.close(self.fd)
        os.close(self.parent_fd)


def make_work_dir(parent):
    """Atomic `mkdir` of a fresh 0700 child under the (realpath'd) parent, like mkdtemp, but relative to a
    pinned parent fd, and opened at once without following links."""
    parent_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    for _ in range(100):
        name = f'vitals-e2e-{secrets.token_hex(4)}'
        try:
            os.mkdir(name, 0o700, dir_fd=parent_fd)
            break
        except FileExistsError:
            continue
    else:
        raise FileExistsError(f'no free work dir name under {parent}')
    return WorkDir(parent_fd, name, open_dir(name, dir_fd=parent_fd), os.path.join(parent, name))


def empty_dir(fd):
    """Delete everything inside the directory open as fd, never resolving a pathname: entries are examined
    with lstat relative to fd, subdirectories opened O_DIRECTORY|O_NOFOLLOW relative to fd and checked against
    that lstat, links and files unlinked (an unlink never follows)."""
    for name in os.listdir(fd):
        st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if stat.S_ISDIR(st.st_mode):
            sub = os.open(name, DIR_OPEN, dir_fd=fd)
            try:
                got = os.fstat(sub)
                if (got.st_dev, got.st_ino) != (st.st_dev, st.st_ino):
                    raise OSError(f'{name} was replaced while emptying')
                empty_dir(sub)
            finally:
                os.close(sub)
            os.rmdir(name, dir_fd=fd)
        else:
            os.unlink(name, dir_fd=fd)


def remove_work_dir(work):
    """Remove the work dir only as the tree pinned at creation. Its contents are deleted through the held fd,
    so renames in a shared parent can't redirect the recursive part; the then-empty entry is removed by name
    only while that name still has the recorded identity (rmdir can only take an empty directory).
    Returns (removed, detail); anything uncertain retains the tree."""
    try:
        if not work.same(os.stat(work.name, dir_fd=work.parent_fd, follow_symlinks=False)):
            return False, f'{work.path} no longer names the work dir created by this run; retained'
        if not work.same(os.fstat(work.fd)):
            return False, f'the held work dir fd changed identity; {work.path} retained'
        empty_dir(work.fd)
        if not work.same(os.stat(work.name, dir_fd=work.parent_fd, follow_symlinks=False)):
            return False, f'emptied the work dir, but {work.path} was renamed meanwhile; the empty dir is left'
        os.rmdir(work.name, dir_fd=work.parent_fd)
        return True, f'removed work dir {work.path}'
    except OSError as e:
        return False, f'cleanup unconfirmed ({type(e).__name__}: {e}); {work.path} retained as far as not yet emptied'


def finish(rows, work, out_fd, keep, log):
    width = max(len(r['name']) for r in rows.rows)
    print()
    for r in rows.rows:
        print(f"{'PASS' if r['ok'] else 'FAIL'}  {r['name']:<{width}}  {r['detail']}")
    ok = rows.all_ok()
    print(f"\n{'PASS' if ok else 'FAIL'}: {sum(r['ok'] for r in rows.rows)}/{len(rows.rows)} checks passed")
    code = 0 if ok else 1
    if work and ok and not keep:
        if out_fd is not None:
            os.close(out_fd)
            out_fd = None
        removed, detail = remove_work_dir(work)
        log(detail)
        if not removed:
            print(f'FAIL: work dir cleanup unconfirmed: {detail}')
            code = 1
    elif work and out_fd is not None:
        try:
            write_report(out_fd, 'host-results.json', {'rows': rows.rows, 'ok': ok})
        except OSError as e:
            log(f'could not write host-results.json: {e}')
        log(f'kept output dir: {os.path.join(work.path, "out")}')
    if out_fd is not None:
        os.close(out_fd)
    if work:
        work.close()
    return code


def host_self_test():
    """Host-side safety cases on a throwaway dir: link-free reads and writes, uuid and staging rules,
    malformed evidence. Returns failure strings."""
    failures = []

    def expect(cond, what):
        if not cond:
            failures.append(what)

    with tempfile.TemporaryDirectory(prefix='vitals-e2e-selftest-') as tmp:
        out = os.path.join(tmp, 'out')
        os.mkdir(out)
        target = os.path.join(tmp, 'outside.txt')
        with open(target, 'w') as f:
            f.write('untouched')
        fd = os.open(out, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            os.symlink(target, os.path.join(out, 'host-results.json'))
            os.symlink(target, os.path.join(out, 'pid1.json'))
            os.mkfifo(os.path.join(out, 'probe.jsonl'))
            write_report(fd, 'host-results.json', {'ok': True})
            expect(open(target).read() == 'untouched', 'host I/O: report written through a symlink')
            expect(not os.path.islink(os.path.join(out, 'host-results.json')), 'host I/O: report link not replaced')
            for name in ('pid1.json', 'probe.jsonl'):
                try:
                    read_regular(name, dir_fd=fd)
                    failures.append(f'host I/O: {name} (link or FIFO) read')
                except EvidenceError:
                    pass
            expect(read_regular('absent.json', dir_fd=fd) is None, 'host I/O: absent file not None')
            expect(probe_ready(fd) is False, 'host I/O: probe_ready accepted a FIFO')

            # Malformed evidence becomes failed rows, never an exception.
            os.unlink(os.path.join(out, 'pid1.json'))
            os.unlink(os.path.join(out, 'probe.jsonl'))
            write_new(os.path.join(out, 'pid1.json'), b'{"problems": "x"}')
            write_new(os.path.join(out, 'results.json'), b'{"rows": [{"name": 1}]}')
            write_new(os.path.join(out, 'probe.jsonl'), b'{"ev": "error"}\n')
            rows = Rows()
            try:
                evidence_rows(rows, fd, 'M', 'u@x', 'X', '/home/u')
                bad = [r['name'] for r in rows.rows if not r['ok']]
                expect(len(bad) == len(rows.rows) == 5, f'host evidence: malformed files gave {rows.rows}')
            except Exception as e:  # noqa: BLE001
                failures.append(f'host evidence: malformed evidence raised {type(e).__name__}: {e}')
        finally:
            os.close(fd)

        for value in ('', '.', '..', '../x', '/tmp/x', 'a/b', None, 3):
            try:
                checked_component(value, 'uuid')
                failures.append(f'stage: uuid {value!r} accepted')
            except StageError:
                pass
        expect(checked_component('vitals-plus@tutunak.github.io', 'uuid') == 'vitals-plus@tutunak.github.io', 'stage: good uuid refused')

        src = os.path.join(tmp, 'src')
        os.makedirs(os.path.join(src, 'helpers'))
        outside = os.path.join(tmp, 'outside-dir')
        os.mkdir(outside)
        with open(os.path.join(outside, 'secret.js'), 'w') as f:
            f.write('outside')
        for name, body in (('extension.js', '//'), ('helpers/notify.js', '// helper')):
            with open(os.path.join(src, name), 'w') as f:
                f.write(body)

        def stage(dest, **kw):
            src_fd = open_dir(src)
            try:
                return stage_tree(src_fd, os.path.join(tmp, dest), 'dom', **kw)
            finally:
                os.close(src_fd)

        for link, kind in ((os.path.join(src, 'helpers', 'linked.js'), 'file'), (os.path.join(src, 'linkdir'), 'dir')):
            os.symlink(target if kind == 'file' else outside, link)
            try:
                stage(f'dest-{kind}')
                failures.append(f'stage: symlinked {kind} copied')
            except StageError:
                pass
            os.unlink(link)
        os.mkfifo(os.path.join(src, 'fifo'))
        try:
            stage('dest-fifo')
            failures.append('stage: FIFO copied')
        except StageError:
            pass
        os.unlink(os.path.join(src, 'fifo'))

        # A directory swapped for a symlink between its check and its open is refused, not followed.
        def swap(relpath):
            if relpath == 'helpers':
                os.rename(os.path.join(src, 'helpers'), os.path.join(tmp, 'helpers-moved'))
                os.symlink(outside, os.path.join(src, 'helpers'))
        try:
            stage('dest-race', on_dir=swap)
            failures.append('stage: directory swapped for a symlink mid-walk was followed')
        except StageError:
            pass
        expect(not os.path.exists(os.path.join(tmp, 'dest-race', 'helpers', 'secret.js')),
               'stage: file from outside the source tree staged')
        os.unlink(os.path.join(src, 'helpers'))
        os.rename(os.path.join(tmp, 'helpers-moved'), os.path.join(src, 'helpers'))

        # The root is pinned: replacing the source path after it was opened changes nothing.
        src_fd = open_dir(src)
        os.rename(src, os.path.join(tmp, 'src-moved'))
        os.symlink(outside, src)
        try:
            stage_tree(src_fd, os.path.join(tmp, 'dest-pinned'), 'dom')
        finally:
            os.close(src_fd)
            os.unlink(src)
            os.rename(os.path.join(tmp, 'src-moved'), src)
        expect(os.path.isfile(os.path.join(tmp, 'dest-pinned', 'helpers', 'notify.js'))
               and not os.path.exists(os.path.join(tmp, 'dest-pinned', 'secret.js')),
               'stage: replaced source root followed instead of the pinned one')
        stage('dest-ok')
        expect(os.path.isfile(os.path.join(tmp, 'dest-ok', 'extension.js')), 'stage: plain tree not staged')

        # Catalogs: staging compiles <domain>.mo from <domain>.po itself; a committed .mo, other .po files and the
        # .pot are not shipped.
        cat_src = os.path.join(tmp, 'cat-src')
        loc = os.path.join(cat_src, 'locale', 'de', 'LC_MESSAGES')
        os.makedirs(loc)
        os.mkdir(os.path.join(cat_src, 'schemas'))
        files = {
            'extension.js': '//',
            'schemas/org.example.cat.gschema.xml': '<schemalist><schema id="org.example.cat" path="/org/example/cat/">'
                                                   '<key name="k" type="b"><default>true</default></key></schema></schemalist>',
            'locale/dom.pot': 'msgid ""\nmsgstr ""\n',
            'locale/de/LC_MESSAGES/dom.po': 'msgid ""\nmsgstr "Content-Type: text/plain; charset=UTF-8\\n"\n\n'
                                            'msgid "Average"\nmsgstr "Durchschnitt"\n',
            'locale/de/LC_MESSAGES/other.po': 'msgid ""\nmsgstr ""\n',
            'locale/de/LC_MESSAGES/dom.mo': 'stale committed catalog',
        }
        for name, body in files.items():
            with open(os.path.join(cat_src, name), 'w') as f:
                f.write(body)
        cat_root = os.path.join(tmp, 'cat-ext')
        os.mkdir(cat_root)
        src_fd = open_dir(cat_src)
        try:
            n = stage_extension(src_fd, cat_root, 'cat@example', 'dom')
        except Exception as e:  # noqa: BLE001
            n = None
            failures.append(f'stage catalogs: {type(e).__name__}: {e}')
        finally:
            os.close(src_fd)
        staged = os.path.join(cat_root, 'cat@example', 'locale')
        mo = os.path.join(staged, 'de', 'LC_MESSAGES', 'dom.mo')
        with open(mo, 'rb') if os.path.isfile(mo) else open(os.devnull, 'rb') as f:
            magic = f.read(4)
        expect(n == 1 and magic in (b'\xde\x12\x04\x95', b'\x95\x04\x12\xde'),
               f'stage catalogs: dom.mo not compiled from dom.po (catalogs {n}, first bytes {magic!r})')
        expect(not any(os.path.exists(os.path.join(staged, p)) for p in ('dom.pot', 'de/LC_MESSAGES/dom.po',
                                                                        'de/LC_MESSAGES/other.po')),
               'stage catalogs: a .po or .pot was staged')

        failures += _teardown_self_test()
        failures += _work_dir_self_test(tmp, outside)
    return failures


class _FakeProc:
    def __init__(self, returncode, running_polls=0):
        self.returncode, self._running = None, running_polls
        self._final = returncode

    def poll(self):
        if self._running > 0:
            self._running -= 1
            return None
        self.returncode = self._final
        return self.returncode


def _teardown_self_test():
    """teardown() against a mocked systemctl: failed launcher with a surviving unit, already-collected unit,
    control-command timeouts, and the registration race."""
    failures = []
    now = [0.0]

    def clock():
        return now[0]

    def sleep(d):
        now[0] += d

    def runner_for(states, calls, raise_all=False):
        def runner(argv, capture_output, text, timeout):
            verb = argv[2]
            calls.append((verb, timeout))
            if timeout > max(0.5, 30 - now[0]) + 1e-9:
                failures.append(f'teardown: {verb} timeout {timeout} exceeds the time left')
            if raise_all:
                now[0] += timeout
                raise subprocess.TimeoutExpired(argv, timeout)
            if verb == 'kill':
                states['killed'] = True
                return subprocess.CompletedProcess(argv, 0, '', '')
            return subprocess.CompletedProcess(argv, 0, states['next'](states) + '\n', '')
        return runner

    def run(proc, forced, states, raise_all=False):
        now[0] = 0.0
        calls = []
        try:
            res = teardown('u', proc, forced, lambda m: None, runner=runner_for(states, calls, raise_all),
                           clock=clock, sleep=sleep)
        except Exception as e:  # noqa: BLE001
            failures.append(f'teardown raised {type(e).__name__}: {e}')
            res = (None, None, None)
        return res, [v for v, _ in calls]

    surviving = {'killed': False, 'next': lambda s: 'inactive' if s['killed'] else 'active'}
    (ok, state, _), verbs = run(_FakeProc(-9), None, surviving)
    if not (ok and verbs.count('kill') >= 1):
        failures.append(f'teardown: launcher died (-9) with the unit active: confirmed {ok}, calls {verbs}')
    collected = {'killed': False, 'next': lambda s: 'inactive'}
    (ok, _, _), verbs = run(_FakeProc(-9), None, collected)
    if not (ok and 'kill' not in verbs):
        failures.append(f'teardown: failed launcher, unit already collected: confirmed {ok}, calls {verbs}')
    (ok, _, _), verbs = run(_FakeProc(0), None, dict(collected))
    if not (ok and verbs == ['is-active']):
        failures.append(f'teardown: normal end: confirmed {ok}, calls {verbs}')
    (ok, state, _), verbs = run(_FakeProc(None, running_polls=10**6), 'test', dict(collected), raise_all=True)
    if ok is not False or 'TimeoutExpired' not in (state or '') or now[0] > 30 + 10.5:
        failures.append(f'teardown: systemctl timeouts: confirmed {ok}, state {state!r}, took {now[0]}s')
    race = {'killed': False, 'n': 0}

    def race_next(s):  # unit unknown to systemd until the launcher registers it, then active until killed
        s['n'] += 1
        if s['n'] < 3:
            s['killed'] = False
            return 'inactive'
        return 'inactive' if s['killed'] else 'active'
    race['next'] = race_next
    (ok, _, rounds), verbs = run(_FakeProc(1, running_polls=3), 'cancel', race)
    if not (ok and rounds >= 4):
        failures.append(f'teardown: registration race: confirmed {ok} after {rounds} rounds, calls {verbs}')
    return failures


def _work_dir_self_test(tmp, outside):
    """remove_work_dir(): removes only the pinned tree, never follows links, retains on a replaced name."""
    failures = []

    def populate(work):
        os.makedirs(os.path.join(work.path, 'out', 'deep'))
        with open(os.path.join(work.path, 'out', 'deep', 'f'), 'w') as f:
            f.write('x')
        os.symlink(os.path.join(outside, 'secret.js'), os.path.join(work.path, 'out', 'link-file'))
        os.symlink(outside, os.path.join(work.path, 'link-dir'))

    parent = os.path.join(tmp, 'parent')
    os.mkdir(parent)
    work = make_work_dir(parent)
    populate(work)
    removed, detail = remove_work_dir(work)
    work.close()
    if not removed or os.path.exists(work.path) or not os.path.isfile(os.path.join(outside, 'secret.js')):
        failures.append(f'work dir: plain removal: {removed} {detail}; outside intact '
                        f'{os.path.isfile(os.path.join(outside, "secret.js"))}')

    # The parent is reorganized: the recorded name now holds someone else's directory.
    work = make_work_dir(parent)
    populate(work)
    os.rename(work.path, os.path.join(parent, 'moved-away'))
    os.mkdir(work.path)
    with open(os.path.join(work.path, 'theirs.txt'), 'w') as f:
        f.write('keep')
    removed, detail = remove_work_dir(work)
    work.close()
    if removed or not os.path.isfile(os.path.join(work.path, 'theirs.txt')) \
            or not os.path.isfile(os.path.join(parent, 'moved-away', 'out', 'deep', 'f')):
        failures.append(f'work dir: replaced name: removed {removed} ({detail}); replacement or original touched')

    # Renamed right after the identity check (before any deletion), or after emptying: only the pinned
    # tree is emptied; the directory now under the recorded name is never touched.
    global empty_dir
    real_empty = empty_dir
    for when in ('before-emptying', 'after-emptying'):
        work = make_work_dir(parent)
        populate(work)
        moved = os.path.join(parent, f'moved-{when}')

        def swap():
            os.rename(work.path, moved)
            os.mkdir(work.path)
            with open(os.path.join(work.path, 'theirs.txt'), 'w') as f:
                f.write('keep')

        def hooked(fd, when=when):
            top = fd == work.fd  # empty_dir recurses through the global name; swap once, at the top level
            if top and when == 'before-emptying':
                swap()
            real_empty(fd)
            if top and when == 'after-emptying':
                swap()
        empty_dir = hooked
        try:
            removed, detail = remove_work_dir(work)
        finally:
            empty_dir = real_empty
        work.close()
        if removed or not os.path.isfile(os.path.join(work.path, 'theirs.txt')) or os.listdir(moved):
            failures.append(f'work dir: renamed {when}: removed {removed} ({detail}); replacement '
                            f'intact {os.path.isfile(os.path.join(work.path, "theirs.txt"))}, '
                            f'pinned tree left {os.listdir(moved)}')
    return failures


# ================================================================ sandbox PID 1

def pid1_main():
    with open('/work/state.json') as f:
        state = json.load(f)
    problems = []
    listing = sorted(os.listdir('/work'))
    if listing != state['manifest']:
        problems.append(f'/work holds {listing}, expected {state["manifest"]}')
    if os.path.exists('/run/dbus/system_bus_socket'):
        problems.append('/run/dbus/system_bus_socket exists')
    if os.path.exists(state['host_home']):
        problems.append(f'real home {state["host_home"]} exists')
    if os.getpid() != 1:
        problems.append(f'stage is pid {os.getpid()}, not 1')
    write_json_atomic('/work/out/pid1.json', {'problems': problems, 'listing': listing})
    if problems:
        print(f'pid1: isolation problems: {problems}', flush=True)
        os._exit(3)

    sysbus = subprocess.Popen(['/usr/bin/dbus-daemon', '--nofork', '--config-file=/work/system.conf',
                               '--print-address'], stdout=subprocess.PIPE)
    ready, _, _ = select.select([sysbus.stdout], [], [], 15)
    address = sysbus.stdout.readline().decode().strip() if ready else ''
    if not address.startswith(SYSTEM_BUS):
        print(f'pid1: private system bus did not start (got {address!r})', flush=True)
        os._exit(4)
    session = subprocess.Popen(['/usr/bin/dbus-run-session', '--config-file=/work/session.conf', '--',
                                '/usr/bin/python3', '-I', '-B', '/src/tools/e2e/run.py', '--stage', 'session'])

    if state.get('debug_hang') == 'pid1':
        # Test mode: a PID 1 that ignores SIGTERM and never polls or reaps; only a SIGKILL of the
        # unit's cgroup can end the sandbox.
        for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(signum, signal.SIG_IGN)
        print('pid1: debug hang: ignoring SIGTERM, blocking', flush=True)
        while True:
            time.sleep(3600)

    # Reap everything (orphans reparent here); exit with the session stage's code. Exiting kills
    # the namespace, which takes the system bus and any leftover helper with it.
    code = 1
    while True:
        try:
            pid, status = os.waitpid(-1, 0)
        except ChildProcessError:
            break
        if pid == session.pid:
            code = os.waitstatus_to_exitcode(status)
            break
        if pid == sysbus.pid:
            print('pid1: private system bus exited early', flush=True)
    print(f'pid1: session stage exited {code}', flush=True)
    sys.stdout.flush()
    os._exit(code if 0 <= code < 256 else 1)


# ================================================================ session stage (inside dbus-run-session)

class ShellDied(Exception):
    pass


class Session:
    def __init__(self, state):
        self.state = state
        self.uuid = state['uuid']
        self.name = state['name']
        self.schema_id = state['schema_id']
        self.schemadir = f'/work/data/gnome-shell/extensions/{self.uuid}/schemas'
        self.probe = '/work/out/probe.jsonl'
        self.rows = Rows()
        self.shell = None
        self.shell_dead_at = None
        self.vitals_enabled = False

    # ---- commands
    def run(self, argv, timeout=20):
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0:
            raise RuntimeError(f'{" ".join(argv)} -> rc {r.returncode}: {r.stderr.strip()}')
        return r.stdout.strip()

    def gs_set(self, schema, key, value, vitals=True):
        extra = ['--schemadir', self.schemadir] if vitals else []
        self.run(['gsettings', *extra, 'set', schema, key, value])

    def gs_get(self, schema, key, vitals=True):
        extra = ['--schemadir', self.schemadir] if vitals else []
        return self.run(['gsettings', *extra, 'get', schema, key])

    def vset(self, key, value):
        self.gs_set(self.schema_id, key, value)

    def ext_state(self):
        out = self.run(['gnome-extensions', 'info', self.uuid])
        for line in out.splitlines():
            if line.strip().startswith('State:'):
                return line.split(':', 1)[1].strip()
        return None

    # ---- waiting
    def alive(self):
        if self.shell.poll() is not None:
            if self.shell_dead_at is None:
                self.shell_dead_at = f'exit {self.shell.returncode}'
            raise ShellDied(f'gnome-shell exited ({self.shell.returncode})')

    def wait_for(self, predicate, timeout, interval=0.2):
        end = time.monotonic() + timeout
        while True:
            self.alive()
            value = predicate()
            if value:
                return value
            if time.monotonic() >= end:
                return value
            time.sleep(interval)

    def events(self):
        return checks.parse_probe(self.probe, final=False)[0]

    def seq(self):
        return checks.last_seq(self.events())

    # ---- steps
    def setup_settings(self):
        self.gs_set('org.gnome.shell', 'disable-user-extensions', 'false', vitals=False)
        self.gs_set('org.gnome.shell', 'enabled-extensions', f"['{PROBE_UUID}']", vitals=False)
        self.gs_set('org.gnome.desktop.media-handling', 'automount', 'false', vitals=False)
        self.gs_set('org.gnome.desktop.media-handling', 'automount-open', 'false', vitals=False)
        self.gs_set('org.gnome.desktop.session', 'idle-delay', 'uint32 0', vitals=False)
        for key, value in (('update-time', '1'), ('memory-notify', 'true'), ('memory-notify-source', '1'),
                           ('memory-notify-warning', '1'), ('memory-notify-critical', '100'),
                           ('memory-colors', '@as []')):
            self.vset(key, value)
        got = {
            'enabled-extensions': self.gs_get('org.gnome.shell', 'enabled-extensions', vitals=False),
            'automount': self.gs_get('org.gnome.desktop.media-handling', 'automount', vitals=False),
            'automount-open': self.gs_get('org.gnome.desktop.media-handling', 'automount-open', vitals=False),
            'idle-delay': self.gs_get('org.gnome.desktop.session', 'idle-delay', vitals=False),
            **{k: self.gs_get(self.schema_id, k) for k in ('update-time', 'memory-notify', 'memory-notify-source',
                                                           'memory-notify-warning', 'memory-notify-critical',
                                                           'memory-colors')},
        }
        want = {'enabled-extensions': f"['{PROBE_UUID}']", 'automount': 'false', 'automount-open': 'false',
                'idle-delay': 'uint32 0', 'update-time': '1', 'memory-notify': 'true', 'memory-notify-source': '1',
                'memory-notify-warning': '1', 'memory-notify-critical': '100', 'memory-colors': '@as []'}
        bad = {k: v for k, v in got.items() if v != want[k]}
        self.rows.add('settings written in the private session (read back)', not bad, bad or 'ok')
        return not bad

    def start_shell(self):
        log = open('/work/out/shell.log', 'wb')
        self.shell = subprocess.Popen(['/usr/bin/gnome-shell', '--headless', '--wayland', '--no-x11',
                                       '--virtual-monitor', '1280x800'],
                                      stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        log.close()

        def owned():
            r = subprocess.run(['gdbus', 'call', '--session', '--dest', 'org.freedesktop.DBus',
                                '--object-path', '/org/freedesktop/DBus',
                                '--method', 'org.freedesktop.DBus.NameHasOwner', 'org.gnome.Shell'],
                               capture_output=True, text=True, timeout=10)
            return r.stdout.strip() == '(true,)'
        t0 = time.monotonic()
        ok = self.wait_for(owned, 60, 0.5)
        self.rows.add('Shell started headless, owns org.gnome.Shell on the private bus', ok,
                      f'{time.monotonic() - t0:.1f}s' if ok else 'timeout 60s')
        if not ok:
            return False
        ready = self.wait_for(lambda: any(e.get('ev') == 'ready' for e in self.events()), 30)
        self.rows.add('probe ready (fresh log)', ready, 'ok' if ready else 'no ready line in 30s')
        if not ready:
            return False
        problems = checks.env_problems(self.events(), {'system_bus': SYSTEM_BUS,
                                                       'session_bus_prefix': SESSION_BUS_PREFIX,
                                                       'host_home': self.state['host_home']})
        env = next(e for e in self.events() if e.get('ev') == 'env')
        self.rows.add('isolation: Shell env = private buses, no host sockets/home', not problems,
                      '; '.join(problems) or f"system {env['system_bus']}, session {env['session_bus']}")
        return not problems

    def target(self, source, warning, critical, colors):
        return {'notify': True, 'source': source, 'warning': warning, 'critical': critical, 'colors': colors}

    def run_steps(self):
        name = self.name
        s_ab = self.target(1, 1, 100, [])
        s_c = self.target(1, 1, 2, [])
        s_d1 = self.target(1, 1, 100, COLORS)
        s_d2 = self.target(0, 1, 100, COLORS)

        seq_enable = self.seq()
        self.vitals_enabled = True
        self.run(['gnome-extensions', 'enable', self.uuid])
        state = self.wait_for(lambda: self.ext_state() == 'ACTIVE' and 'ACTIVE', 20)
        wrapped = any(e.get('ev') == 'vitals-wrapped' for e in self.events())
        self.rows.add('load: Vitals ACTIVE in the private Shell, probe wrapped it', state == 'ACTIVE' and wrapped,
                      f'state {self.ext_state()}, wrapped {wrapped}')
        if state != 'ACTIVE' or not wrapped:
            return

        # a. one warning, normal urgency, from a reading that observed S_ab.
        warn = self.wait_for(lambda: checks.first_qualifying_add(self.events(), seq_enable, name, seq_enable, s_ab,
                                                                 0.01, 1.0), 20)
        ok = bool(warn) and warn['title'] == checks.WARNING_TITLE and warn['urgency'] == checks.URGENCY_NORMAL
        self.rows.add('a. warning: source = metadata name, title, normal urgency', ok,
                      warn and f"seq {warn['seq']} source {warn['source_title']!r} title {warn['title']!r} "
                               f"urgency {warn['urgency']} body {warn['body']!r}" or 'no qualifying add in 20s')
        if not ok:
            return

        # b. no repeat while readings keep arriving in the warning band.
        t_add = time.monotonic()
        def enough():
            done = checks.qualifying_readings(self.events(), warn['seq'], seq_enable, s_ab, 0.01, 1.0)
            return len(done) >= 3 and time.monotonic() - t_add >= 5 and done
        done = self.wait_for(enough, 20)
        events = self.events()
        seq_b_end = checks.last_seq(events)
        adds = [e for e in checks.vitals_notification_events(events, name, (checks.ADD,))
                if seq_enable < e['seq'] <= seq_b_end]
        band = [e for e in events if e.get('ev') == 'reading-start' and seq_enable < e['seq'] <= seq_b_end]
        out_of_band = [e['raw'] for e in band if checks.raw_percent(e.get('raw')) is None
                       or not 0.01 <= e['raw'] < 1.0]
        ok = bool(done) and len(adds) == 1 and not out_of_band
        self.rows.add('b. no repeat: 1 warning add over >=5s with >=3 fresh readings in band', ok,
                      f'{len(adds)} add(s), {len(done or [])} qualifying reading-done after the add, '
                      f'{time.monotonic() - t_add:.1f}s, out-of-band raws {out_of_band}')

        # c. critical replaces the warning once critical drops below usage.
        seq_c = self.seq()
        self.vset('memory-notify-critical', '2')
        applied = self.wait_for(lambda: checks.applied_point(self.events(), seq_c, s_c, 1), 20)
        crit = applied and self.wait_for(lambda: checks.first_qualifying_add(self.events(), seq_c, name, applied, s_c,
                                                                             0.02, 1.0), 20)
        events = self.events()
        # The warning must be removed by the critical's own qualifying invocation, before the add.
        removed = checks.replacement_removal(events, warn['id'], crit) if crit else None
        ok = (bool(crit) and crit['title'] == checks.CRITICAL_TITLE and crit['urgency'] == checks.URGENCY_CRITICAL
              and removed is not None)
        early = [e['seq'] for e in events if e.get('ev') == checks.REMOVE and e.get('id') == warn['id']]
        self.rows.add('c. critical: title, critical urgency, warning replaced by the same reading', ok,
                      f'applied at reset seq {applied}; ' + (
                          f"add seq {crit['seq']} (inv {crit['inv']}) urgency {crit['urgency']} body {crit['body']!r}; "
                          f"warning removed at seq {removed['seq'] if removed else None} in that reading"
                          + ('' if removed else f' (removals of the warning: seqs {early})') if crit
                          else 'no qualifying critical add'))

        # d1. custom thresholds back to warning 1 / critical 100 (custom can only warn), colours set.
        seq_d = self.seq()
        self.vset('memory-notify-critical', '100')
        self.vset('memory-colors', str(COLORS))
        applied = self.wait_for(lambda: checks.applied_point(self.events(), seq_d, s_d1, 2), 20)
        w1 = applied and self.wait_for(lambda: checks.first_qualifying_add(
            self.events(), seq_d, name, applied, s_d1, 0.01, 1.0, title=checks.WARNING_TITLE), 20)
        more = w1 and self.wait_for(lambda: len(checks.qualifying_readings(self.events(), w1['seq'], applied,
                                                                          s_d1)) >= 2, 20)
        events = self.events()
        table = checks.invocations(events)
        crit_d1 = [e for e in checks.vitals_notification_events(events, name, (checks.ADD,))
                   if e['seq'] > seq_d and e.get('title') == checks.CRITICAL_TITLE
                   and table.get(e.get('inv'), {}).get('start', {}).get('settings', {}).get('source') == 1]
        ok = bool(w1) and 'warning at 1%' in (w1.get('body') or '') and bool(more) and not crit_d1
        self.rows.add('d1. custom source, critical 100: warning only (body warning at 1%)', ok,
                      f'applied at reset seq {applied}; ' + (f"add seq {w1['seq']} body {w1['body']!r}" if w1
                                                             else 'no qualifying warning add')
                      + f'; critical adds under custom: {len(crit_d1)}')

        # d2. colour source: only the colour bands can make this reading critical.
        seq_d2 = self.seq()
        self.vset('memory-notify-source', '0')
        applied = self.wait_for(lambda: checks.applied_point(self.events(), seq_d2, s_d2, 1), 20)
        c2 = applied and self.wait_for(lambda: checks.first_qualifying_add(
            self.events(), seq_d2, name, applied, s_d2, 0.03, 1.0, title=checks.CRITICAL_TITLE), 20)
        ok = bool(c2) and c2['urgency'] == checks.URGENCY_CRITICAL and 'critical at 3%' in (c2.get('body') or '')
        detail = f'applied at reset seq {applied}; '
        if c2:
            start = checks.invocations(self.events())[c2['inv']]['start']
            detail += f"add seq {c2['seq']} body {c2['body']!r}, raw {start['raw']:.4f}, observed {start['settings']}"
        else:
            detail += 'no qualifying critical add'
        self.rows.add('d2. colour source: critical at 3% from memory-colors', ok, detail)

        # e. disable removes the source; the extension reaches exactly INACTIVE.
        seq_e = self.seq()
        self.vitals_enabled = False
        self.run(['gnome-extensions', 'disable', self.uuid])
        removed = self.wait_for(lambda: [e for e in self.events() if e.get('ev') == 'source-removed'
                                         and e['seq'] > seq_e and checks.is_vitals(e, name)], 10)
        states = []

        def inactive():
            s = self.ext_state()
            states.append(s)
            return s in ('INACTIVE', 'ERROR') and s
        final_state = self.wait_for(inactive, 15)
        time.sleep(2.5)  # > 2 polling periods at update-time 1
        events = self.events()
        destroyed = [e['seq'] for e in events if e.get('ev') == 'vitals-destroyed' and e['seq'] > seq_e]
        # The probe keeps its wrappers on the destroyed button's notifier, values and sensors.
        later_readings = [e for e in events if e.get('ev') == 'reading-start' and destroyed and e['seq'] > destroyed[0]]
        later_vitals = [e for e in events if removed and e['seq'] > removed[0]['seq'] and checks.is_vitals(e, name)
                        and e.get('ev') in ('source-added', checks.ADD)]
        active = checks.active_vitals_sources(events, name)
        ok = (bool(removed) and bool(destroyed) and final_state == 'INACTIVE' and not later_readings
              and not later_vitals and not active)
        self.rows.add('e. disable: source removed, 0 Vitals sources, State INACTIVE, nothing after', ok,
                      f"source-removed seq {removed[0]['seq'] if removed else None}, button destroyed seq "
                      f"{destroyed[0] if destroyed else None}, states seen {sorted(set(s for s in states if s))}, "
                      f"active sources {sorted(active)}, readings after destroy {len(later_readings)}, "
                      f"Vitals adds after removal {len(later_vitals)}")

    def main(self):
        try:
            if self.setup_settings() and self.start_shell():
                if self.state.get('debug_hang') in ('session', 'pid1'):
                    for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                        signal.signal(signum, signal.SIG_IGN)
                    print('session: debug hang after ready: ignoring SIGTERM, blocking', flush=True)
                    while True:
                        time.sleep(3600)
                self.run_steps()
        except ShellDied as e:
            self.rows.add('session stage', False, str(e))
        except Exception as e:  # noqa: BLE001
            self.rows.add('session stage', False, f'{type(e).__name__}: {e}\n{traceback.format_exc()}')
        finally:
            if self.shell is not None:
                alive = self.shell.poll() is None
                self.rows.add('f. Shell alive until teardown', alive and self.shell_dead_at is None,
                              'alive' if alive else f'exited early ({self.shell.returncode})')
                if alive and self.vitals_enabled:
                    # A step failed before e: disable Vitals first, so its timers don't run into the
                    # Shell's shutdown and bury the real failure in the log.
                    try:
                        self.run(['gnome-extensions', 'disable', self.uuid], timeout=10)
                        self.wait_for(lambda: self.ext_state() == 'INACTIVE', 5)
                    except Exception as e:  # noqa: BLE001
                        print(f'session: cleanup disable failed: {e}', flush=True)
                self.shell.terminate()
                try:
                    self.shell.wait(10)
                except subprocess.TimeoutExpired:
                    self.shell.kill()
                    self.shell.wait()
            events, parse_problems = checks.parse_probe(self.probe, final=True)
            problems = parse_problems + checks.global_problems(events, self.name, self.state['marker'], final=True)
            self.rows.add('probe log rules (errors, tagging, one active, no critical under critical 100)',
                          not problems, '; '.join(problems[:5]) or f'{len(events)} lines')
            write_json_atomic('/work/out/results.json', {'rows': self.rows.rows})
        return 0 if self.rows.all_ok() else 1


def session_main():
    with open('/work/state.json') as f:
        state = json.load(f)
    return Session(state).main()


# ================================================================ entry

def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--stage', choices=['pid1', 'session'], help=argparse.SUPPRESS)
    parser.add_argument('--workdir', help='parent dir for the fresh private work dir (default: system temp dir)')
    parser.add_argument('--keep', action='store_true', help='keep the work dir (logs, probe JSON) after a PASS')
    parser.add_argument('--source-dir', help='stage the extension from this dir instead of the checkout')
    parser.add_argument('--runtime-max', type=int, default=300, help='RuntimeMaxSec of the transient unit (s)')
    parser.add_argument('--deadline', type=int, default=240, help='driver deadline before forced teardown (s)')
    parser.add_argument('--self-test', action='store_true', help='run the synthetic checks only')
    parser.add_argument('--scan-marker', metavar='TOKEN', help='report marked processes and the unit state')
    parser.add_argument('--debug-hang', choices=['session', 'pid1'],
                        help='test mode: sandbox stage hangs after the probe is ready (pid1: PID 1 also ignores '
                             'SIGTERM and never polls)')
    parser.add_argument('--debug-cancel-after-popen', action='store_true',
                        help='test mode: cancel the run right after starting systemd-run (before it registers the unit)')
    parser.add_argument('--debug-delay-launch', type=float, default=0, metavar='S',
                        help='test mode: start systemd-run only after S seconds (to cancel before it registers the unit)')
    parser.add_argument('--debug-print-pid', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.stage == 'pid1':
        return pid1_main()
    if args.stage == 'session':
        return session_main()
    if args.self_test:
        failures = checks.self_test() + host_self_test()
        for f in failures:
            print(f'FAIL  {f}')
        print('self-test: ' + ('PASS' if not failures else f'FAIL ({len(failures)})'))
        return 1 if failures else 0
    if args.scan_marker:
        hits, unreadable = scan_marker(args.scan_marker)
        state = unit_state(f'vitals-e2e-{args.scan_marker}')
        print(json.dumps({'marked': hits, 'unreadable': unreadable, 'unit': state}))
        return 1 if hits or state not in ('inactive', 'unknown') else 0
    return host_main(args)


if __name__ == '__main__':
    sys.exit(main())
