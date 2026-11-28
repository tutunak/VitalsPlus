// Test stub loaded by stubs/gjs before the real helper: injects the settings faults named by TEST_FAULT
// (comma-separated).
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import {programArgs} from 'system';
const [flag, helper, ...rest] = programArgs;
if (flag !== '-m') throw new Error('stub expects -m');
programArgs.splice(0, programArgs.length, ...rest);
const faults = (GLib.getenv('TEST_FAULT') ?? '').split(',');
const fault = name => faults.includes(name);
if (fault('readonly-enabled'))
    Gio.Settings.prototype.is_writable = function (k) { return k !== 'enabled-extensions'; };
if (fault('setter-false')) {
    const orig = Gio.Settings.prototype.set_strv;
    Gio.Settings.prototype.set_strv = function (k, v) { if (k === 'disabled-extensions') return false; return orig.call(this, k, v); };
}
if (fault('apply-lost')) {   // apply silently drops the write: read-back must catch it
    Gio.Settings.prototype.apply = function () { this.revert(); };
}
if (fault('persist-fail')) {
    // The keyfile backend took the write into its cache, but the file cannot be replaced: the settings dir turns
    // read-only between the writer's first read and its apply. Only a check from another process sees it.
    const orig = Gio.Settings.prototype.apply;
    Gio.Settings.prototype.apply = function () {
        GLib.chmod(`${GLib.get_user_config_dir()}/glib-2.0/settings`, 0o555);
        orig.call(this);
    };
}
if (fault('migrate-race') && helper.endsWith('/migrate.js') && rest[0] === 'empty') {
    // Another writer sets a Vitals Plus value after the copy's first emptiness check, just before the last one.
    const schema = Gio.SettingsSchemaSource.new_from_directory(rest[1], null, false).lookup(rest[2], false);
    new Gio.Settings({settings_schema: schema}).set_int('update-time', 7);
    Gio.Settings.sync();
}
if (fault('old-reset') && helper.endsWith('/migrate.js') && rest[0] === 'verify') {
    // Another writer resets the old path after the copy's sync, before the verification reads.
    const schema = Gio.SettingsSchemaSource.new_from_directory(rest[3], null, false).lookup(rest[4], false);
    const old = new Gio.Settings({settings_schema: schema});
    for (const k of schema.list_keys())
        old.reset(k);
    Gio.Settings.sync();
}
await import(`file://${helper}`);
