/* Throwaway e2e probe: records MessageTray events and Vitals memory readings as JSON lines.
   Only ever installed into the sandbox's temporary data dir by tools/e2e/run.py. */

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const READING_KEY = '_memory_usage_';

export default class VitalsE2eProbe extends Extension {
    enable() {
        this._marker = GLib.getenv('VITALS_E2E_MARKER') ?? '';
        this._vitalsUuid = GLib.getenv('VITALS_E2E_UUID') ?? '';
        this._seq = 0;
        this._nextId = 0;
        this._nextInv = 0;
        this._currentInv = null;
        this._ids = new Map();
        this._sources = new Set();
        this._restore = [];
        this._button = null;
        this._encoder = new TextEncoder();

        let logPath = GLib.getenv('VITALS_E2E_PROBE_LOG');
        this._stream = logPath
            ? Gio.File.new_for_path(logPath).append_to(Gio.FileCreateFlags.NONE, null)
            : null;

        this._settings = null;
        try {
            this._settings = this._vitalsSettings();
        } catch (e) {
            this._logError('settings', null, e);
        }

        let hostHome = GLib.getenv('VITALS_E2E_HOST_HOME') ?? '';
        let exists = path => GLib.file_test(path, GLib.FileTest.EXISTS);
        this._log('env', {
            system_bus: GLib.getenv('DBUS_SYSTEM_BUS_ADDRESS'),
            session_bus: GLib.getenv('DBUS_SESSION_BUS_ADDRESS'),
            marker_env: this._marker !== '',
            home: GLib.get_home_dir(),
            runtime_dir: GLib.get_user_runtime_dir(),
            host_system_socket_exists: exists('/run/dbus/system_bus_socket'),
            runtime_bus_socket_exists: exists(GLib.build_filenamev([GLib.get_user_runtime_dir(), 'bus'])),
            host_home: hostHome,
            host_home_exists: hostHome !== '' && exists(hostHome),
        });

        Main.messageTray.connectObject(
            'source-added', (_tray, source) => this._guarded(() => this._watchSource(source, 'source-added')),
            'source-removed', (_tray, source) => this._guarded(() => this._onSourceRemoved(source)),
            this);
        for (let source of Main.messageTray.getSources())
            this._watchSource(source, 'source-existing');

        // Wrap the live Vitals button before the Shell adds it: its first memory read is async,
        // so it completes only after addToStatusArea() has returned.
        let probe = this;
        this._origAddToStatusArea = Main.panel.addToStatusArea;
        this._addToStatusArea = function (role, indicator, ...rest) {
            probe._guarded(() => probe._onIndicator(indicator));
            return probe._origAddToStatusArea.call(this, role, indicator, ...rest);
        };
        Main.panel.addToStatusArea = this._addToStatusArea;

        this._log('ready', {});
    }

    disable() {
        if (Main.panel.addToStatusArea === this._addToStatusArea)
            Main.panel.addToStatusArea = this._origAddToStatusArea;
        this._addToStatusArea = null;
        this._origAddToStatusArea = null;

        this._dropButton();

        Main.messageTray.disconnectObject(this);
        for (let source of this._sources)
            source.disconnectObject(this);
        this._sources.clear();
        this._ids.clear();

        this._log('disabled', {});
        this._stream?.close(null);
        this._stream = null;
        this._settings = null;
        this._encoder = null;
    }

    _vitalsSettings() {
        let dir = GLib.getenv('VITALS_E2E_SCHEMA_DIR');
        let id = GLib.getenv('VITALS_E2E_SCHEMA_ID');
        let source = Gio.SettingsSchemaSource.new_from_directory(
            dir, Gio.SettingsSchemaSource.get_default(), false);
        let schema = source.lookup(id, false);
        if (!schema)
            throw new Error(`schema ${id} not found in ${dir}`);
        return new Gio.Settings({settings_schema: schema});
    }

    _snapshot() {
        let s = this._settings;
        if (!s)
            return null;
        return {
            notify: s.get_boolean('memory-notify'),
            source: s.get_int('memory-notify-source'),
            warning: s.get_int('memory-notify-warning'),
            critical: s.get_int('memory-notify-critical'),
            colors: s.get_strv('memory-colors'),
        };
    }

    _log(ev, fields) {
        if (!this._stream)
            return;
        let line = JSON.stringify({
            seq: ++this._seq,
            t_us: GLib.get_monotonic_time(),
            run: this._marker,
            ev,
            ...fields,
        });
        this._stream.write_all(this._encoder.encode(`${line}\n`), null);
        this._stream.flush(null);
    }

    _logError(where, inv, e) {
        this._log('error', {where, inv, message: String(e), stack: e?.stack ?? ''});
    }

    _guarded(fn) {
        try {
            fn();
        } catch (e) {
            this._logError('probe', this._currentInv, e);
        }
    }

    _idFor(object) {
        let id = this._ids.get(object);
        if (id === undefined) {
            id = ++this._nextId;
            this._ids.set(object, id);
        }
        return id;
    }

    _watchSource(source, ev) {
        if (this._sources.has(source))
            return;
        this._sources.add(source);
        source.connectObject(
            'notification-added', (src, n) => this._guarded(() => this._onNotification('notification-added', src, n)),
            'notification-removed', (src, n) => this._guarded(() => this._onNotification('notification-removed', src, n)),
            this);
        this._log(ev, {source_id: this._idFor(source), source_title: source.title, inv: this._currentInv});
        for (let n of source.notifications ?? [])
            this._onNotification('notification-existing', source, n);
    }

    _onSourceRemoved(source) {
        source.disconnectObject(this);
        this._sources.delete(source);
        this._log('source-removed', {source_id: this._idFor(source), source_title: source.title, inv: this._currentInv});
        this._ids.delete(source);
    }

    _onNotification(ev, source, n) {
        this._log(ev, {
            id: this._idFor(n),
            source_id: this._idFor(source),
            source_title: source.title,
            title: n.title,
            body: n.body,
            urgency: n.urgency,
            inv: this._currentInv,
        });
        if (ev === 'notification-removed')
            this._ids.delete(n);
    }

    _onIndicator(indicator) {
        if (indicator?._extensionObject?.uuid !== this._vitalsUuid || this._vitalsUuid === '')
            return;
        this._dropButton();
        this._button = indicator;

        let probe = this;
        let notifier = indicator._notifier;

        this._wrap(notifier, 'onReading', original => function (key, value, ...rest) {
            if (key !== READING_KEY)
                return probe._call('onReading', null, () => original.call(this, key, value, ...rest));

            let inv = ++probe._nextInv;
            probe._log('reading-start', {inv, key, raw: value, settings: probe._snapshot()});
            let outer = probe._currentInv;
            probe._currentInv = inv;
            let result;
            try {
                result = original.call(this, key, value, ...rest);
            } catch (e) {
                probe._logError('onReading', inv, e);
                throw e;
            } finally {
                probe._currentInv = outer;
            }
            probe._log('reading-done', {inv});
            return result;
        });

        this._wrap(notifier, '_resetState', original => function (...args) {
            let before = probe._snapshot();
            let result = probe._call('_resetState', probe._currentInv, () => original.apply(this, args));
            probe._log('reset', {inv: probe._currentInv, before, after: probe._snapshot()});
            return result;
        });

        for (let [object, name] of [
            [indicator._values, 'returnIfDifferent'],
            [indicator, '_updateDisplay'],
            [indicator._sensors, '_returnValue'],
        ]) {
            this._wrap(object, name, original => function (...args) {
                return probe._call(name, probe._currentInv, () => original.apply(this, args));
            });
        }

        // The wrappers stay on the destroyed button's objects until the probe's own disable(), so a
        // call into them after Vitals' disable() is still recorded.
        indicator.connectObject('destroy', () => this._guarded(() => this._onButtonDestroyed()), this);
        this._log('vitals-wrapped', {uuid: this._vitalsUuid});
    }

    _onButtonDestroyed() {
        this._button?.disconnectObject(this);
        this._button = null;
        this._log('vitals-destroyed', {});
    }

    // Runs fn; an exception is logged as an `error` line, then rethrown unchanged.
    _call(where, inv, fn) {
        try {
            return fn();
        } catch (e) {
            this._logError(where, inv, e);
            throw e;
        }
    }

    _wrap(object, name, makeWrapper) {
        let original = object[name];
        let hadOwn = Object.prototype.hasOwnProperty.call(object, name);
        object[name] = makeWrapper(original);
        this._restore.push(() => {
            if (hadOwn)
                object[name] = original;
            else
                delete object[name];
        });
    }

    _dropButton() {
        for (let restore of this._restore.reverse())
            restore();
        this._restore = [];
        this._button?.disconnectObject(this);
        this._button = null;
    }
}
