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
import shutil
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
ZIP_EXCLUDE_TOP = {'README.md', 'howtouse.gif', 'AGENTS.md', 'tools', 'vitals.zip'}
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


def unit_state(unit):
    r = subprocess.run(['systemctl', '--user', 'is-active', f'{unit}.service'],
                       capture_output=True, text=True, timeout=15)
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


def stage_extension(source, dest):
    """Copy the release zip's file set from `source` into `dest`, compile .mo and schemas there."""
    def ignore(directory, names):
        rel = os.path.relpath(directory, source)
        skipped = {n for n in names if n.startswith('.') or n == '__pycache__'}
        if rel.split(os.sep)[0] == 'locale':
            skipped |= {n for n in names if n.endswith('.po') or n == 'vitals.pot'}
        if rel == 'schemas':
            skipped.add('gschemas.compiled')
        return skipped

    os.makedirs(dest)
    for name in sorted(os.listdir(source)):
        if name.startswith('.') or name in ZIP_EXCLUDE_TOP:
            continue
        src = os.path.join(source, name)
        if os.path.isdir(src):
            shutil.copytree(src, os.path.join(dest, name), ignore=ignore, symlinks=False)
        else:
            shutil.copy2(src, os.path.join(dest, name))

    locale = os.path.join(source, 'locale')
    for lang in sorted(os.listdir(locale)) if os.path.isdir(locale) else []:
        po = os.path.join(locale, lang, 'LC_MESSAGES', 'vitals.po')
        if os.path.isfile(po):
            mo_dir = os.path.join(dest, 'locale', lang, 'LC_MESSAGES')
            os.makedirs(mo_dir, exist_ok=True)
            subprocess.run(['msgfmt', po, '-o', os.path.join(mo_dir, 'vitals.mo')], check=True,
                           capture_output=True, timeout=60)
    subprocess.run(['glib-compile-schemas', '--strict', os.path.join(dest, 'schemas')], check=True,
                   capture_output=True, text=True, timeout=60)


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


def force_teardown(unit, log):
    """The only thing the driver ever signals: its own transient unit, by name."""
    r = subprocess.run(['systemctl', '--user', 'kill', '--signal=SIGKILL', f'{unit}.service'],
                       capture_output=True, text=True, timeout=15)
    log(f'systemctl --user kill --signal=SIGKILL {unit}.service -> rc {r.returncode} {r.stderr.strip()}')


def wait_unit_ended(unit, timeout):
    end = time.monotonic() + timeout
    state = unit_state(unit)
    while state not in ('inactive', 'unknown') and time.monotonic() < end:
        time.sleep(0.2)
        state = unit_state(unit)
    return state


def host_main(args):
    checkout = os.path.dirname(os.path.dirname(HERE))
    source = os.path.realpath(args.source_dir) if args.source_dir else checkout
    home = pwd.getpwuid(os.getuid()).pw_dir
    rows = Rows()

    def log(msg):
        print(f'[e2e] {msg}', flush=True)

    failures = checks.self_test()
    rows.add('self-test (scanner, attribution, rules)', not failures, '; '.join(failures) or 'all synthetic cases ok')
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
    child = tempfile.mkdtemp(prefix='vitals-e2e-', dir=parent)
    child_st = os.lstat(child)
    out = os.path.join(child, 'out')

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
        with open(os.path.join(source, 'metadata.json')) as f:
            meta = json.load(f)
        uuid, ext_name, schema_id = meta['uuid'], meta['name'], meta['settings-schema']
        ext_root = os.path.join(child, 'data', 'gnome-shell', 'extensions')
        stage_extension(source, os.path.join(ext_root, uuid))
        probe_dest = os.path.join(ext_root, PROBE_UUID)
        os.makedirs(probe_dest)
        for name in ('metadata.json', 'extension.js'):
            shutil.copy2(os.path.join(HERE, 'probe', name), probe_dest)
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
        rows.add('stage (zip file set, .mo, schemas --strict, probe)', True, f'uuid {uuid}, name {ext_name!r}')
    except Exception as e:  # noqa: BLE001
        rows.add('stage (zip file set, .mo, schemas --strict, probe)', False, f'{type(e).__name__}: {e}')
        return finish(rows, child, child_st, keep=True, log=log)

    write_json_atomic(os.path.join(out, 'run-info.json'), {'token': token, 'unit': unit, 'driver_pid': os.getpid()})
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

    def on_signal(signum, frame):
        raise Interrupted(signal.Signals(signum).name)

    for signum in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, on_signal)

    probe_path = os.path.join(out, 'probe.jsonl')
    mid_scan = None
    forced = None
    proc = None
    sandbox_log = open(os.path.join(out, 'sandbox.log'), 'wb')
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=sandbox_log, stderr=subprocess.STDOUT,
                                start_new_session=True, close_fds=True)
        if args.debug_print_pid:
            log(f'systemd-run pid {proc.pid}')
        deadline = time.monotonic() + args.deadline
        while True:
            try:
                proc.wait(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                pass
            if mid_scan is None and probe_ready(probe_path):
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
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        for signum in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(signum, signal.SIG_IGN)
        if forced or proc is None or proc.poll() is None:
            log(f'forced teardown: {forced}')
            force_teardown(unit, log)
        ended = wait_unit_ended(unit, 30)
        run_exit = None
        if proc is not None:
            try:
                run_exit = proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                run_exit = 'still running (not signalled)'
        sandbox_log.close()

    rows.add('sandbox run completed without forced teardown', forced is None, forced or f'systemd-run exit {run_exit}')
    rows.add('unit ended (inactive/unknown)', ended in ('inactive', 'unknown'), f'{unit}.service: {ended}')

    # Evidence written inside the sandbox.
    pid1 = read_json(os.path.join(out, 'pid1.json'))
    if pid1 is None:
        rows.add('isolation: sandbox PID 1 checks', False, 'pid1.json missing')
    else:
        rows.add('isolation: sandbox PID 1 checks', not pid1['problems'],
                 '; '.join(pid1['problems']) or f"/work = {pid1['listing']}, no host bus socket, no real home")
    inner = read_json(os.path.join(out, 'results.json'))
    if inner is None:
        rows.add('sandbox results', False, 'results.json missing (stage did not finish)')
    else:
        rows.extend(inner['rows'])

    events, parse_problems = checks.parse_probe(probe_path, final=True)
    problems = parse_problems + checks.global_problems(events, ext_name, token, final=True)
    rows.add('host re-check: probe log rules', not problems, '; '.join(problems[:5]) or f'{len(events)} lines')
    env_problems = checks.env_problems(events, {'system_bus': SYSTEM_BUS, 'session_bus_prefix': SESSION_BUS_PREFIX,
                                                'host_home': home})
    rows.add('host re-check: Shell env = private buses', not env_problems, '; '.join(env_problems) or 'ok')

    shell_log = os.path.join(out, 'shell.log')
    if os.path.exists(shell_log):
        with open(shell_log, encoding='utf-8', errors='replace') as f:
            text = f.read()
        found = checks.scan_log(text, checks.log_needles([uuid, PROBE_UUID], ext_name))
        rows.add('shell log: no errors attributed to Vitals or the probe', not found,
                 ' | '.join(' / '.join(entry) for entry in found)[:600] or f'{len(text.splitlines())} lines scanned')
    else:
        rows.add('shell log: no errors attributed to Vitals or the probe', False, 'shell.log missing')

    dconf_after = dconf_state(dconf_paths)
    leaks = dconf_leaks(dconf_paths)
    rows.add('real dconf db unchanged (sha256, mtime)', dconf_before == dconf_after,
             json.dumps(dconf_after) if dconf_before == dconf_after else
             f'before {dconf_before} after {dconf_after}; the probe uuid is '
             f'{"PRESENT" if leaks else "absent"} in it, so a write by the live session is '
             f'{"ruled out" if leaks else "possible"}: check, then re-run')
    rows.add('real dconf db holds no test setting (probe uuid)', not leaks,
             f'found in {leaks}' if leaks else 'absent')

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

    return finish(rows, child, child_st, keep=args.keep, log=log)


def probe_ready(path):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return any('"ev":"ready"' in line for line in f)
    except FileNotFoundError:
        return False


def read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return None


def finish(rows, child, child_st, keep, log):
    width = max(len(r['name']) for r in rows.rows)
    print()
    for r in rows.rows:
        print(f"{'PASS' if r['ok'] else 'FAIL'}  {r['name']:<{width}}  {r['detail']}")
    ok = rows.all_ok()
    print(f"\n{'PASS' if ok else 'FAIL'}: {sum(r['ok'] for r in rows.rows)}/{len(rows.rows)} checks passed")
    if child:
        out = os.path.join(child, 'out')
        if ok and not keep:
            st = os.lstat(child)
            if stat.S_ISDIR(st.st_mode) and (st.st_dev, st.st_ino) == (child_st.st_dev, child_st.st_ino):
                shutil.rmtree(child)
                log(f'removed work dir {child}')
            else:
                log(f'work dir {child} changed identity; not removed')
        else:
            write_json_atomic(os.path.join(out, 'host-results.json'), {'rows': rows.rows, 'ok': ok})
            log(f'kept output dir: {out}')
    return 0 if ok else 1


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
        removed = [e for e in events if e.get('ev') == checks.REMOVE and e.get('id') == warn['id']]
        ok = (bool(crit) and crit['title'] == checks.CRITICAL_TITLE and crit['urgency'] == checks.URGENCY_CRITICAL
              and bool(removed) and removed[0]['seq'] < crit['seq'])
        self.rows.add('c. critical: title, critical urgency, warning removed before the add', ok,
                      f'applied at reset seq {applied}; ' + (
                          f"add seq {crit['seq']} urgency {crit['urgency']} body {crit['body']!r}; "
                          f"warning removed at seq {removed[0]['seq'] if removed else None}" if crit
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
    parser.add_argument('--debug-print-pid', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.stage == 'pid1':
        return pid1_main()
    if args.stage == 'session':
        return session_main()
    if args.self_test:
        failures = checks.self_test()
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
