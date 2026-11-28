"""Pure checks for tools/e2e: probe-log parsing and rules, shell-log scanning, self-tests.

No I/O beyond reading the files passed in; used both by the host driver and inside the sandbox.
"""

import json
import re

WARNING_TITLE = 'Memory usage is high'
CRITICAL_TITLE = 'Memory usage is critical'
URGENCY_NORMAL = 1
URGENCY_CRITICAL = 3

ADD = 'notification-added'
REMOVE = 'notification-removed'


# ---------------------------------------------------------------- probe log

def parse_probe_text(text, final):
    """Return (events, problems). An unterminated last line is ignored while polling and is a
    problem at the end (final=True); any other unparsable line is always a problem."""
    events, problems = [], []
    lines = text.split('\n')
    tail = lines.pop()  # '' when the text ends with a newline
    if tail and final:
        problems.append(f'partial last probe line: {tail[:120]!r}')
    for number, line in enumerate(lines, 1):
        try:
            event = json.loads(line)
            if not isinstance(event, dict):
                raise ValueError('not an object')
            seq = event.get('seq')
            if not isinstance(seq, int) or isinstance(seq, bool) or not isinstance(event.get('ev'), str):
                raise ValueError('no integer seq or string ev')
        except ValueError as e:
            problems.append(f'probe line {number} unparsable ({e}): {line[:120]!r}')
            continue
        events.append(event)
    return events, problems


def parse_probe(path, final):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            text = f.read()
    except FileNotFoundError:
        return [], ['probe log missing'] if final else []
    return parse_probe_text(text, final)


def last_seq(events):
    return events[-1]['seq'] if events else 0


def invocations(events):
    """inv id -> {'start': event, 'done': event|None, 'error': bool}"""
    table = {}
    for e in events:
        ev, inv = e.get('ev'), e.get('inv')
        if ev == 'reading-start':
            table[inv] = {'start': e, 'done': None, 'error': False}
        elif ev == 'reading-done' and inv in table:
            table[inv]['done'] = e
        elif ev == 'error' and inv in table:
            table[inv]['error'] = True
    return table


def is_vitals(e, name):
    return e.get('source_title') == name


def vitals_notification_events(events, name, kinds=(ADD, REMOVE)):
    return [e for e in events if e.get('ev') in kinds and is_vitals(e, name)]


def raw_percent(raw):
    """The notifier's registry rule: raw 0-1 fraction x 100. None for non-numbers."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return raw * 100


def applied_point(events, after_seq, target, expected_resets):
    """seq of the reset from which `target` is in effect, or None while not (yet) there.

    Each changed key emits one `changed::` signal and so one _resetState() call. The point is the
    first reset at or after the expected_resets-th one since after_seq whose settings read just
    before and just after the original _resetState() both equal the target."""
    resets = [e for e in events if e.get('ev') == 'reset' and e['seq'] > after_seq]
    for e in resets[expected_resets - 1:]:
        if e.get('before') == target and e.get('after') == target:
            return e['seq']
    return None


def qualifying(inv_table, inv, applied_seq, target, raw_min=None, raw_max=None):
    """True when invocation `inv` started after applied_seq, observed exactly `target`, ended in
    reading-done without an error, and its raw value is within [raw_min, raw_max)."""
    entry = inv_table.get(inv)
    if not entry or entry['done'] is None or entry['error']:
        return False
    start = entry['start']
    if start['seq'] <= applied_seq or start.get('settings') != target:
        return False
    raw = start.get('raw')
    if raw_percent(raw) is None:
        return False
    if raw_min is not None and raw < raw_min:
        return False
    if raw_max is not None and raw >= raw_max:
        return False
    return True


def qualifying_readings(events, after_seq, applied_seq, target, raw_min=None, raw_max=None):
    table = invocations(events)
    return [entry['done'] for inv, entry in table.items()
            if entry['done'] is not None and entry['start']['seq'] > after_seq
            and qualifying(table, inv, applied_seq, target, raw_min, raw_max)]


def first_qualifying_add(events, after_seq, name, applied_seq, target, raw_min=None, raw_max=None, title=None):
    table = invocations(events)
    for e in vitals_notification_events(events, name, (ADD,)):
        if e['seq'] <= after_seq:
            continue
        if title is not None and e.get('title') != title:
            continue
        if qualifying(table, e.get('inv'), applied_seq, target, raw_min, raw_max):
            return e
    return None


def replacement_removal(events, old_id, add):
    """The removal of notification old_id that replaced it with `add`: emitted during the same reading
    invocation as the add (so after the step's applied point, when that invocation qualifies) and before it.
    None when the old notification went any other way (earlier, untagged, or never)."""
    if not add or add.get('inv') is None:
        return None
    for e in events:
        if (e.get('ev') == REMOVE and e.get('id') == old_id and e.get('inv') == add['inv']
                and e['seq'] < add['seq']):
            return e
    return None


def active_vitals_sources(events, name):
    active = set()
    for e in events:
        if not is_vitals(e, name):
            continue
        if e.get('ev') in ('source-added', 'source-existing'):
            active.add(e.get('source_id'))
        elif e.get('ev') == 'source-removed':
            active.discard(e.get('source_id'))
    return active


def global_problems(events, name, marker, final):
    """Rules that hold over the whole probe log."""
    problems = []
    for index, e in enumerate(events, 1):
        if e.get('seq') != index:
            problems.append(f'probe seq {e.get("seq")} at line {index}: lines missing or the probe restarted')
            break
    for e in events:
        if e.get('run') != marker:
            problems.append(f'probe line seq {e.get("seq")} has run {e.get("run")!r}, not this run\'s marker')
            break
    for e in events:
        if e.get('ev') == 'error':
            problems.append(f'probe error line seq {e["seq"]} in {e.get("where")}: {e.get("message")}')

    table = invocations(events)
    active = set()
    for e in events:
        if e.get('ev') not in (ADD, REMOVE) or not is_vitals(e, name):
            continue
        if e['ev'] == REMOVE:
            active.discard(e.get('id'))
            continue
        if active:
            problems.append(f'Vitals add seq {e["seq"]} while notification(s) {sorted(active)} still active')
        active.add(e.get('id'))
        inv = e.get('inv')
        entry = table.get(inv)
        if inv is None or entry is None:
            problems.append(f'Vitals add seq {e["seq"]} carries no reading invocation')
            continue
        if entry['done'] is None:
            if final:
                problems.append(f'Vitals add seq {e["seq"]}: its invocation {inv} never logged reading-done')
        settings = entry['start'].get('settings') or {}
        critical = e.get('urgency') == URGENCY_CRITICAL or e.get('title') == CRITICAL_TITLE
        raw = entry['start'].get('raw')
        if (critical and settings.get('source') == 1 and settings.get('critical') == 100
                and raw_percent(raw) is not None and raw < 1.0):
            problems.append(f'critical add seq {e["seq"]} from invocation {inv} that observed custom thresholds '
                            f'with critical 100 (raw {raw})')
    return problems


def env_problems(events, expected):
    """expected: {'system_bus': exact, 'session_bus_prefix': prefix, 'host_home': path}."""
    envs = [e for e in events if e.get('ev') == 'env']
    if not envs:
        return ['probe env line missing']
    env = envs[0]
    problems = []
    if env.get('system_bus') != expected['system_bus']:
        problems.append(f'Shell DBUS_SYSTEM_BUS_ADDRESS is {env.get("system_bus")!r}, not the private bus')
    session = env.get('session_bus') or ''
    if not session.startswith(expected['session_bus_prefix']):
        problems.append(f'Shell DBUS_SESSION_BUS_ADDRESS is {session!r}, not the private bus')
    if env.get('host_system_socket_exists') is not False:
        problems.append('host system bus socket path /run/dbus/system_bus_socket exists inside the sandbox')
    if env.get('runtime_bus_socket_exists') is not False:
        problems.append('a session bus socket exists at $XDG_RUNTIME_DIR/bus inside the sandbox')
    if env.get('host_home') != expected['host_home'] or env.get('host_home_exists') is not False:
        problems.append(f'real home {expected["host_home"]!r} visible inside the sandbox (or not checked)')
    if env.get('marker_env') is not True:
        problems.append('run marker missing from the Shell environment')
    return problems


# ---------------------------------------------------------------- shell log

# Any GLib critical (`Gjs-CRITICAL **:`, `GNOME Shell-CRITICAL **:` from console.error, ...) is a headline too.
HEADLINE = re.compile(r'JS ERROR|Exception|TypeError|ReferenceError|-CRITICAL \*\*:')
# Stack lines that follow a headline: GJS `name@file:line:col` frames, the Shell's `Stack trace:` header,
# and the `== Stack trace for context 0x... ==` dump with `#N  addr  b|i|I  file:line (addr @ off)` frames.
FRAME = re.compile(r'^\s*(?:[^\s@]*@\S+:\d+(?::\d+)?'
                   r'|Stack trace:'
                   r'|== Stack trace for context \S+ =='
                   r'|#\d+\s+[0-9a-fA-F]+\s+\S+\s+\S+:\d+\s+\(.*\))\s*$')


def scan_log(text, needles):
    """Error entries (headline + following stack lines) attributed to any needle.
    Blank lines stay inside an entry only when stack lines follow them (the Shell prints
    `headline`, a blank line, `Stack trace:`, frames). Returns a list of entries, each a list of lines."""
    lines = text.splitlines()
    found = []
    i = 0
    while i < len(lines):
        if not HEADLINE.search(lines[i]):
            i += 1
            continue
        entry = [lines[i]]
        i += 1
        while i < len(lines):
            j = i
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and FRAME.match(lines[j]):
                entry.append(lines[j])
                i = j + 1
            else:
                break
        if any(needle in line for line in entry for needle in needles):
            found.append(entry)
    return found


def log_needles(uuids, name):
    needles = []
    for uuid in uuids:
        needles += [f'/{uuid}/', f'Extension {uuid}', uuid]
    needles.append(f'{name}: ')
    return needles


# ---------------------------------------------------------------- self-tests

def _ev(seq, ev, **fields):
    return {'seq': seq, 't_us': seq * 1000, 'run': 'M', 'ev': ev, **fields}


def self_test():
    """Returns a list of failure strings; empty means all synthetic cases behaved."""
    failures = []

    def expect(cond, what):
        if not cond:
            failures.append(what)

    uuid = 'vitals-plus@tutunak.github.io'
    needles = log_needles([uuid, 'vitals-e2e-probe@localhost'], 'Vitals')
    async_error = '\n'.join([
        'Gjs-Message: 12:00:00.000: JS LOG: unrelated',
        'JS ERROR: TypeError: this._source is null',
        f'_show@file:///work/data/gnome-shell/extensions/{uuid}/notifier.js:140:13',
        f'onReading@file:///work/data/gnome-shell/extensions/{uuid}/notifier.js:98:18',
        '@resource:///org/gnome/shell/ui/init.js:21:20',
        'Gjs-Message: next entry',
    ])
    expect(len(scan_log(async_error, needles)) == 1, 'scanner: async error named only in a frame not flagged')
    shell_only = '\n'.join([
        'JS ERROR: TypeError: actor is null',
        '_init@resource:///org/gnome/shell/ui/panel.js:10:5',
        '@resource:///org/gnome/shell/ui/init.js:21:20',
        f'some later line mentioning {uuid}',
    ])
    expect(scan_log(shell_only, needles) == [], 'scanner: Shell-only error (uuid on a later non-frame line) flagged')
    dump = '\n'.join([
        '(gnome-shell:106): Gjs-CRITICAL **: 13:11:40.983: Object Gjs_ui_messageTray_MessageTray (0x55), has been '
        'already disposed — impossible to connect to any signal on it.',
        '== Stack trace for context 0x55636e37fa40 ==',
        '#0   7ffe1124a9f0 b   resource:///org/gnome/shell/misc/signalTracker.js:123 (178672a5a10 @ 101)',
        f'#7   556371c922a8 i   file:///work/data/gnome-shell/extensions/{uuid}/notifier.js:170 (1b0bafffdbf0 @ 310)',
        '',
    ])
    expect(len(scan_log(dump, needles)) == 1, 'scanner: Gjs-CRITICAL stack dump naming the uuid only in a frame missed')
    expect(scan_log(dump.replace(uuid, 'other@ext'), needles) == [], 'scanner: stack dump of another extension flagged')
    shell_layout = [
        '(gnome-shell:106): GNOME Shell-CRITICAL **: 13:25:22.403: TypeError: this._source is null',
        '',
        'Stack trace:',
        f'  _show@file:///work/data/gnome-shell/extensions/{uuid}/notifier.js:140:13',
        '  @resource:///org/gnome/shell/ui/init.js:20:20',
        '  ',
        '',
    ]
    unrelated = [
        '(gnome-shell:106): GNOME Shell-CRITICAL **: 13:25:22.404: Gio.DBusError: GDBus.Error: unrelated',
        '',
        'Stack trace:',
        '  asyncCallback@resource:///org/gnome/gjs/modules/core/overrides/Gio.js:115:23',
        '  ',
        f'invoking IsSupported() failed: a non-stack line that mentions {uuid}',
    ]
    found = scan_log('\n'.join(shell_layout + unrelated), needles)
    expect(len(found) == 1 and found[0][1] == 'Stack trace:' and 'notifier.js' in found[0][2],
           'scanner: Shell layout (blank line, Stack trace:, frames) with a Vitals frame missed or merged')
    expect(scan_log('\n'.join(unrelated), needles) == [],
           'scanner: unrelated Shell-layout entry flagged by a following non-stack line')
    expect(len(scan_log('Vitals: cannot show notification: TypeError: x', needles)) == 1,
           'scanner: notifier console.error not flagged')
    expect(len(scan_log(f'(gnome-shell:7): Gjs-CRITICAL **: Extension {uuid}: boom', needles)) == 1,
           'scanner: Gjs-CRITICAL naming the uuid not flagged')

    expected = {'system_bus': 'unix:path=/run/e2e/system_bus_socket',
                'session_bus_prefix': 'unix:path=/run/e2e/session_bus_socket', 'host_home': '/home/u'}
    good_env = _ev(1, 'env', system_bus=expected['system_bus'],
                   session_bus='unix:path=/run/e2e/session_bus_socket,guid=1', marker_env=True,
                   host_system_socket_exists=False, runtime_bus_socket_exists=False,
                   host_home='/home/u', host_home_exists=False)
    expect(env_problems([good_env], expected) == [], 'env: private buses rejected')
    expect(env_problems([{**good_env, 'system_bus': 'unix:path=/run/dbus/system_bus_socket'}], expected),
           'env: host system bus accepted')
    expect(env_problems([{**good_env, 'session_bus': 'unix:path=/run/user/1000/bus'}], expected),
           'env: host session bus accepted')
    expect(env_problems([{**good_env, 'host_system_socket_exists': True}], expected),
           'env: visible host socket accepted')
    expect(env_problems([], expected), 'env: missing env line accepted')

    s_ab = {'notify': True, 'source': 1, 'warning': 1, 'critical': 100, 'colors': []}
    colors = ['0 0 1 0', '2 1 1 0', '3 1 0 0']
    s_d1 = {**s_ab, 'colors': colors}
    s_d2 = {**s_d1, 'source': 0}

    def add(seq, inv, title, urgency, nid=1, sid=1):
        return _ev(seq, ADD, id=nid, source_id=sid, source_title='Vitals', title=title, body='',
                   urgency=urgency, inv=inv)

    # Review-2 replay: a warning after the colour write but before the d1 reset does not complete d1.
    log = [
        _ev(1, 'reset', inv=None, before={**s_ab, 'critical': 100}, after={**s_ab, 'critical': 100}),
        _ev(2, 'reading-start', inv=1, raw=0.5, settings=s_d1),
        add(3, 1, WARNING_TITLE, URGENCY_NORMAL),
        _ev(4, 'reading-done', inv=1),
        _ev(5, 'reset', inv=None, before=s_d1, after=s_d1),
    ]
    expect(applied_point(log, 0, s_d1, 2) == 5, 'attribution: second reset not taken as the d1 point')
    expect(first_qualifying_add(log, 0, 'Vitals', 5, s_d1, title=WARNING_TITLE) is None,
           'attribution: warning before the d1 reset counted for d1')
    expect(applied_point(log[:4], 0, s_d1, 2) is None, 'attribution: d1 applied before its second reset')
    # A critical from an invocation started before the d2 reset does not count for d2.
    log = [
        _ev(1, 'reading-start', inv=1, raw=0.5, settings=s_d2),
        _ev(2, 'reset', inv=None, before=s_d2, after=s_d2),
        add(3, 1, CRITICAL_TITLE, URGENCY_CRITICAL),
        _ev(4, 'reading-done', inv=1),
    ]
    expect(first_qualifying_add(log, 0, 'Vitals', 2, s_d2) is None,
           'attribution: critical from an invocation started before the reset counted')
    # A reset whose before/after reads differ is not a point.
    log = [_ev(1, 'reset', inv=None, before=s_d1, after=s_d2)]
    expect(applied_point(log, 0, s_d2, 1) is None, 'attribution: torn reset accepted')

    # Global rules.
    base = [good_env]
    log = base + [
        _ev(2, 'reading-start', inv=1, raw=0.5, settings=s_ab),
        add(3, 1, CRITICAL_TITLE, URGENCY_CRITICAL),
        _ev(4, 'reading-done', inv=1),
    ]
    log = [{**e, 'run': 'M'} for e in log]
    expect(any('critical 100' in p for p in global_problems(log, 'Vitals', 'M', True)),
           'global: critical under custom critical 100 accepted')
    log = [{**e, 'run': 'M'} for e in base + [
        _ev(2, 'reading-start', inv=1, raw=0.5, settings=s_ab),
        add(3, 1, WARNING_TITLE, URGENCY_NORMAL)]]
    expect(any('never logged reading-done' in p for p in global_problems(log, 'Vitals', 'M', True)),
           'global: add without reading-done accepted at EOF')
    expect(not any('never logged' in p for p in global_problems(log, 'Vitals', 'M', False)),
           'global: pending invocation failed while polling')
    log = [{**e, 'run': 'M'} for e in base + [add(2, None, WARNING_TITLE, URGENCY_NORMAL)]]
    expect(any('no reading invocation' in p for p in global_problems(log, 'Vitals', 'M', True)),
           'global: untagged add accepted')
    log = [{**e, 'run': 'M'} for e in base + [
        _ev(2, 'reading-start', inv=1, raw=0.5, settings=s_ab),
        add(3, 1, WARNING_TITLE, URGENCY_NORMAL, nid=1),
        _ev(4, 'reading-done', inv=1),
        _ev(5, 'reading-start', inv=2, raw=0.5, settings=s_ab),
        add(6, 2, CRITICAL_TITLE, URGENCY_CRITICAL, nid=2),
        _ev(7, 'reading-done', inv=2)]]
    expect(any('still active' in p for p in global_problems(log, 'Vitals', 'M', True)),
           'global: warning and critical both active accepted')
    log = [{**e, 'run': 'M'} for e in base + [_ev(2, 'error', where='_updateDisplay', inv=None, message='x')]]
    expect(global_problems(log, 'Vitals', 'M', True), 'global: error line accepted')
    log = [{**e, 'run': 'M'} for e in base + [_ev(3, 'ready')]]
    expect(any('seq' in p for p in global_problems(log, 'Vitals', 'M', True)), 'global: seq gap accepted')
    log = [{**e, 'run': 'OTHER'} for e in base]
    expect(global_problems(log, 'Vitals', 'M', True), 'global: stale run marker accepted')

    # Step c: the warning's removal must come from the critical's own (qualifying) invocation, before it.
    s_c = {**s_ab, 'critical': 2}
    warn = [_ev(1, 'reading-start', inv=1, raw=0.5, settings=s_ab), add(2, 1, WARNING_TITLE, URGENCY_NORMAL, nid=4),
            _ev(3, 'reading-done', inv=1)]
    good = warn + [
        _ev(4, 'reset', inv=None, before=s_c, after=s_c),
        _ev(5, 'reading-start', inv=2, raw=0.5, settings=s_c),
        _ev(6, REMOVE, id=4, source_id=1, source_title='Vitals', inv=2),
        add(7, 2, CRITICAL_TITLE, URGENCY_CRITICAL, nid=6),
        _ev(8, 'reading-done', inv=2),
    ]
    crit = first_qualifying_add(good, 3, 'Vitals', 4, s_c, 0.02, 1.0)
    expect(crit is not None and replacement_removal(good, 4, crit) is not None,
           'replacement: removal inside the critical invocation rejected')
    early = warn + [  # the reviewer's replay: warning and source removed during step b, ids cleared
        _ev(4, REMOVE, id=4, source_id=1, source_title='Vitals', inv=None),
        _ev(5, 'reset', inv=None, before=s_c, after=s_c),
        _ev(6, 'reading-start', inv=2, raw=0.5, settings=s_c),
        add(7, 2, CRITICAL_TITLE, URGENCY_CRITICAL, nid=6),
        _ev(8, 'reading-done', inv=2),
    ]
    crit = first_qualifying_add(early, 3, 'Vitals', 5, s_c, 0.02, 1.0)
    expect(crit is not None and replacement_removal(early, 4, crit) is None,
           'replacement: warning removed before the critical step accepted')
    expect(replacement_removal(good, 4, None) is None, 'replacement: accepted without a critical add')

    events, problems = parse_probe_text('{"seq": 1, "ev": "a"}\n{"seq": 2, "ev": "b"', final=True)
    expect(len(events) == 1 and problems, 'parse: partial last line accepted at EOF')
    events, problems = parse_probe_text('{"seq": 1, "ev": "a"}\n{"seq": 2, "ev": "b"', final=False)
    expect(len(events) == 1 and not problems, 'parse: partial last line failed while polling')
    events, problems = parse_probe_text('{"seq": 1, "ev": "a"}\nnot json\n', final=False)
    expect(problems, 'parse: garbage line accepted')
    events, problems = parse_probe_text('{"ev": "error", "message": "x"}\n{"seq": "2", "ev": "ready"}\n'
                                        '{"seq": true, "ev": "ready"}\n{"seq": 4}\n', final=True)
    expect(events == [] and len(problems) == 4, 'parse: line without an integer seq or string ev accepted')

    # Qualifying readings need the warning band and reading-done.
    log = [
        _ev(1, 'reading-start', inv=1, raw=1.0, settings=s_ab), _ev(2, 'reading-done', inv=1),
        _ev(3, 'reading-start', inv=2, raw=0.5, settings=s_ab),
        _ev(4, 'reading-start', inv=3, raw=0.5, settings=s_ab), _ev(5, 'reading-done', inv=3),
    ]
    got = qualifying_readings(log, 0, 0, s_ab, 0.01, 1.0)
    expect([e['inv'] for e in got] == [3], 'readings: out-of-band or unfinished reading counted')
    return failures
