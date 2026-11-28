// Test stub loaded by stubs/gjs before the real helper: injects the settings fault named by TEST_FAULT.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import {programArgs} from 'system';
const [flag, helper, ...rest] = programArgs;
if (flag !== '-m') throw new Error('stub expects -m');
programArgs.splice(0, programArgs.length, ...rest);
const fault = GLib.getenv('TEST_FAULT');
if (fault === 'readonly-enabled')
    Gio.Settings.prototype.is_writable = function (k) { return k !== 'enabled-extensions'; };
if (fault === 'setter-false') {
    const orig = Gio.Settings.prototype.set_strv;
    Gio.Settings.prototype.set_strv = function (k, v) { if (k === 'disabled-extensions') return false; return orig.call(this, k, v); };
}
if (fault === 'apply-lost') {   // apply silently drops the write: read-back must catch it
    Gio.Settings.prototype.apply = function () { this.revert(); };
}
await import(`file://${helper}`);
