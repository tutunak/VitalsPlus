/* gjs -m tools/tests/notifier.test.js
   Runs notifier.js against MessageTray test doubles for the Shell 45 API and the 46+ API.
   Without an argument it re-runs itself once per API generation (module caching keeps one per process). */
import GLib from 'gi://GLib';
import system from 'system';

const testFile = GLib.filename_from_uri(import.meta.url)[0];
const testsDir = GLib.path_get_dirname(testFile);
const repoDir = GLib.path_get_dirname(GLib.path_get_dirname(testsDir));
const version = system.programArgs[0];

if (!version) {
    let failed = false;
    for (let v of ['45.8', '50.6']) {
        let [, out, err, status] = GLib.spawn_sync(null, ['gjs', '-m', testFile, v], null, GLib.SpawnFlags.SEARCH_PATH, null);
        let decoder = new TextDecoder();
        print(`== Shell ${v} API\n${decoder.decode(out)}${decoder.decode(err)}`);
        if (status !== 0)
            failed = true;
    }
    system.exit(failed ? 1 : 0);
}

globalThis.VITALS_TEST_SHELL_VERSION = version;

const {equal, finish, test} = await import('./assert.js');
const {events} = await import('./mocks/state.js');
const Main = await import('./mocks/main.js');
const MessageTray = await import('./mocks/messageTray.js');

// Load notifier.js with its Shell imports pointed at the test doubles.
const mock = name => GLib.filename_to_uri(GLib.build_filenamev([testsDir, 'mocks', name]), null);
const [, bytes] = GLib.file_get_contents(GLib.build_filenamev([repoDir, 'notifier.js']));
let source = new TextDecoder().decode(bytes)
    .replace("'resource:///org/gnome/shell/ui/main.js'", `'${mock('main.js')}'`)
    .replace("'resource:///org/gnome/shell/ui/messageTray.js'", `'${mock('messageTray.js')}'`)
    .replace("'resource:///org/gnome/shell/misc/config.js'", `'${mock('config.js')}'`)
    .replace("'resource:///org/gnome/shell/extensions/extension.js'", `'${mock('extension.js')}'`)
    .replaceAll("'./helpers/", `'${GLib.filename_to_uri(repoDir, null)}/helpers/`);
if (source.includes('resource:///'))
    throw new Error('notifier.js has a Shell import this test does not mock');
const tmpDir = GLib.dir_make_tmp('vitals-notifier-XXXXXX');
const tmpFile = GLib.build_filenamev([tmpDir, 'notifier.js']);
GLib.file_set_contents(tmpFile, source);
const {Notifier} = await import(GLib.filename_to_uri(tmpFile, null));
GLib.unlink(tmpFile);
GLib.rmdir(tmpDir);

class FakeSettings {
    constructor(values) {
        this.values = {
            'memory-notify': true, 'memory-notify-source': 1, 'memory-notify-warning': 80,
            'memory-notify-critical': 90, 'memory-colors': [], ...values,
        };
        this.handlers = [];
    }

    get_boolean(key) {
        return this.values[key];
    }

    get_int(key) {
        return this.values[key];
    }

    get_strv(key) {
        return this.values[key];
    }

    set(key, value) {
        this.values[key] = value;
        for (let h of this.handlers.filter(h => h.signal === `changed::${key}`))
            h.callback(this, key);
    }

    connectObject(...args) {
        let owner = args.pop();
        for (let i = 0; i < args.length; i += 2)
            this.handlers.push({signal: args[i], callback: args[i + 1], owner});
    }

    disconnectObject(owner) {
        this.handlers = this.handlers.filter(h => h.owner !== owner);
    }
}

const extension = {metadata: {name: 'Vitals Test Name'}, path: '/ext'};
const KEY = '_memory_usage_';

function setup(values = {}) {
    events.length = 0;
    Main.messageTray.sources.length = 0;
    let settings = new FakeSettings(values);
    return {settings, notifier: new Notifier(extension, settings)};
}

function live() {
    return Main.messageTray.sources.flatMap(s => s.notifications);
}

const iconPath = icon => icon?.get_file?.().get_path?.() ?? JSON.stringify(icon);

test('notifications off: nothing is shown and no key is watched', () => {
    let {settings, notifier} = setup({'memory-notify': false});
    notifier.onReading(KEY, 0.99);
    equal(Main.messageTray.sources.length, 0);
    equal(notifier.watchedKeys(), []);
    settings.set('memory-notify', true);
    equal(notifier.watchedKeys(), [KEY]);
    notifier.destroy();
});

test('warning: one source titled from metadata, file icons, normal urgency, body', () => {
    let {notifier} = setup();
    notifier.onReading(KEY, 0.5);
    equal(Main.messageTray.sources.length, 0, 'below warning');
    notifier.onReading(KEY, 0.854);
    equal(Main.messageTray.sources.length, 1);
    let source = Main.messageTray.sources[0];
    equal(source.title, 'Vitals Test Name');
    let sourceIcon = source.icon ?? source.getIcon();
    equal(iconPath(sourceIcon), '/ext/icons/original/system-symbolic.svg', 'source icon');
    let [n] = live();
    equal(n.title, 'Memory usage is high');
    equal(n.body, '85% of memory is in use (warning at 80%).');
    equal(n.urgency, MessageTray.Urgency.NORMAL);
    equal(iconPath(n.gicon), '/ext/icons/original/memory-symbolic.svg', 'notification icon');
    notifier.onReading(KEY, 0.86);
    equal(live().length, 1, 'no repeat');
    notifier.destroy();
});

test('warning -> critical replaces: old destroyed before the new one is added, one live notification', () => {
    let {notifier} = setup();
    notifier.onReading(KEY, 0.81);
    events.length = 0;
    notifier.onReading(KEY, 0.93);
    let kinds = events.map(e => e[0]);
    let destroyAt = events.findIndex(e => e[0] === 'destroy-notification' && e[1] === 'Memory usage is high');
    let addAt = events.findIndex(e => e[0] === 'add-notification' && e[1] === 'Memory usage is critical');
    equal(destroyAt >= 0 && addAt > destroyAt, true, `order ${JSON.stringify(kinds)}`);
    equal(events[destroyAt][2], MessageTray.NotificationDestroyedReason.REPLACED, 'reason');
    equal(Main.messageTray.sources.length, 1, 'one source (recreated after auto-destroy)');
    let [n] = live();
    equal(live().length, 1);
    equal(n.title, 'Memory usage is critical');
    equal(n.body, '93% of memory is in use (critical at 90%).');
    equal(n.urgency, MessageTray.Urgency.CRITICAL);
    notifier.destroy();
});

test('straight to critical sends one notification', () => {
    let {notifier} = setup();
    notifier.onReading(KEY, 0.99);
    equal(events.filter(e => e[0] === 'add-notification').length, 1);
    equal(live()[0].title, 'Memory usage is critical');
    notifier.destroy();
});

test('source cleared by the user: no resend while high, new source after recovery', () => {
    let {notifier} = setup();
    notifier.onReading(KEY, 0.95);
    Main.messageTray.sources[0].destroy(MessageTray.NotificationDestroyedReason.DISMISSED);
    equal(Main.messageTray.sources.length, 0);
    notifier.onReading(KEY, 0.96);
    equal(Main.messageTray.sources.length, 0, 'level kept, nothing resent');
    notifier.onReading(KEY, 0.5);
    notifier.onReading(KEY, 0.82);
    equal(Main.messageTray.sources.length, 1);
    equal(live()[0].title, 'Memory usage is high');
    notifier.destroy();
});

test('notification dismissed alone: next level change creates a fresh notification', () => {
    let {notifier} = setup();
    notifier.onReading(KEY, 0.81);
    live()[0].destroy(MessageTray.NotificationDestroyedReason.DISMISSED);
    equal(Main.messageTray.sources.length, 0, 'source went with its last notification');
    notifier.onReading(KEY, 0.91);
    equal(live().map(n => n.title), ['Memory usage is critical']);
    notifier.destroy();
});

test('settings change resets the state; the next reading may notify again', () => {
    let {settings, notifier} = setup();
    notifier.onReading(KEY, 0.85);
    notifier.onReading(KEY, 0.85);
    equal(events.filter(e => e[0] === 'add-notification').length, 1);
    settings.set('memory-colors', ['70 1 0 0']);
    notifier.onReading(KEY, 0.85);
    equal(events.filter(e => e[0] === 'add-notification').length, 2);
    equal(live().length, 1, 'replaced, not stacked');
    notifier.destroy();
});

test('colour source: fractional breakpoint shown as configured', () => {
    let {notifier} = setup({'memory-notify-source': 0, 'memory-colors': ['50 0 1 0', '79.9 1 0 0']});
    notifier.onReading(KEY, 0.7996);
    equal(live()[0].body, '80% of memory is in use (critical at 79.9%).');
    notifier.destroy();
});

test('other keys and non-numeric values are ignored', () => {
    let {notifier} = setup();
    notifier.onReading('_memory_swap_usage_', 0.99);
    notifier.onReading(KEY, 'disabled');
    notifier.onReading(KEY, '');
    notifier.onReading(KEY, NaN);
    equal(Main.messageTray.sources.length, 0);
    notifier.destroy();
});

test('destroy removes the source and its notification and disconnects settings', () => {
    let {settings, notifier} = setup();
    notifier.onReading(KEY, 0.95);
    notifier.destroy();
    equal(Main.messageTray.sources.length, 0);
    equal(settings.handlers.length, 0);
    let last = events[events.length - 1];
    equal(last[0], 'destroy-source');
    equal(last[2], MessageTray.NotificationDestroyedReason.SOURCE_CLOSED);
});

test('destroy without any notification is safe', () => {
    let {notifier} = setup();
    notifier.destroy();
    equal(Main.messageTray.sources.length, 0);
});

finish();
