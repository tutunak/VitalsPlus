// SPDX-License-Identifier: GPL-2.0-or-later
// Copyright (c) 2026 Dmitrii Kotov (tutunak)

/* Desktop notifications when a watched sensor crosses a threshold (shell process only). */

import Gio from 'gi://Gio';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as MessageTray from 'resource:///org/gnome/shell/ui/messageTray.js';
import * as Config from 'resource:///org/gnome/shell/misc/config.js';

import {gettext as _} from 'resource:///org/gnome/shell/extensions/extension.js';

import {sensorCatalog} from './helpers/catalog.js';
import {
    Level,
    LevelTracker,
    effectiveThresholds,
    formatThreshold,
    formatUsage,
} from './helpers/notify.js';

// Shell 46 replaced the positional Source/Notification constructors with GObject properties,
// showNotification() with addNotification() and setUrgency() with the urgency property.
const SHELL_MAJOR = parseInt(Config.PACKAGE_VERSION.split('.')[0]);
const PROPERTY_API = SHELL_MAJOR >= 46;

const ICON_DIR = '/icons/original/';
const SOURCE_ICON = sensorCatalog['system']['icon'];

// Sensors that can notify. Adding one needs an entry here, its schema keys
// (<prefix>, <prefix>-source, <prefix>-warning, <prefix>-critical) and preference rows.
// convert(raw, settings) returns the value in the unit its color thresholds use (as values.js
// displays it, e.g. temperature honoring the `unit` setting); settingsKeys lists any extra
// keys convert() reads, so changing them resets the sensor's state.
export function watchedSensors() {
    return [
        {
            key: '_memory_usage_',
            prefix: 'memory-notify',
            colorsKey: 'memory-colors',
            icon: sensorCatalog['memory']['icon'],
            convert: raw => raw * 100,
            settingsKeys: [],
            max: 100,
            margin: 5,
            warningTitle: _('Memory usage is high'),
            criticalTitle: _('Memory usage is critical'),
            warningBody: _('%d%% of memory is in use (warning at %s%%).'),
            criticalBody: _('%d%% of memory is in use (critical at %s%%).'),
        },
    ];
}

export class Notifier {
    constructor(extension, settings, sensors = watchedSensors()) {
        this._extension = extension;
        this._settings = settings;
        this._source = null;
        this._states = new Map();

        for (let entry of sensors) {
            let state = {entry, tracker: new LevelTracker(entry.margin), notification: null};
            this._states.set(entry.key, state);
            this._resetState(state);

            let keys = [entry.prefix, `${entry.prefix}-source`, `${entry.prefix}-warning`,
                `${entry.prefix}-critical`, entry.colorsKey, ...(entry.settingsKeys ?? [])];
            for (let key of keys)
                this._settings.connectObject(`changed::${key}`, () => this._resetState(state), this);
        }
    }

    _resetState(state) {
        let {entry} = state;
        state.tracker.reset(effectiveThresholds({
            source: this._settings.get_int(`${entry.prefix}-source`),
            colors: this._settings.get_strv(entry.colorsKey),
            warning: this._settings.get_int(`${entry.prefix}-warning`),
            critical: this._settings.get_int(`${entry.prefix}-critical`),
            sensorKey: entry.key,
            max: entry.max,
        }));
    }

    // Keys of sensors with notifications on; the panel must query them even when not pinned.
    watchedKeys() {
        let keys = [];
        for (let [key, state] of this._states) {
            if (this._settings.get_boolean(state.entry.prefix))
                keys.push(key);
        }
        return keys;
    }

    onReading(key, rawValue) {
        let state = this._states.get(key);
        if (!state || !this._settings.get_boolean(state.entry.prefix))
            return;

        if (typeof rawValue === 'string' && rawValue.trim() === '')
            return;
        let value = Number(rawValue);
        if (!Number.isFinite(value))
            return;

        let converted = state.entry.convert(value, this._settings);
        let level = state.tracker.update(converted);
        if (level !== Level.NONE)
            this._show(state, level, converted);
    }

    _show(state, level, value) {
        let {entry} = state;
        let critical = level === Level.CRITICAL;
        let thresholds = state.tracker.thresholds;
        let threshold = critical ? thresholds.critical : thresholds.warning;
        let title = critical ? entry.criticalTitle : entry.warningTitle;
        let body = (critical ? entry.criticalBody : entry.warningBody)
            .format(formatUsage(value), formatThreshold(threshold));

        // Replace, don't stack. Destroying the source's last notification makes the Shell
        // destroy the source too; the destroy handlers clear both references.
        if (state.notification)
            state.notification.destroy(MessageTray.NotificationDestroyedReason.REPLACED);

        try {
            let source = this._ensureSource();
            let gicon = this._fileIcon(entry.icon);
            let urgency = critical ? MessageTray.Urgency.CRITICAL : MessageTray.Urgency.NORMAL;
            let notification;
            if (PROPERTY_API) {
                notification = new MessageTray.Notification({source, title, body, gicon, urgency});
            } else {
                notification = new MessageTray.Notification(source, title, body, {gicon});
                notification.setUrgency(urgency);
            }

            notification.connect('destroy', () => {
                if (state.notification === notification)
                    state.notification = null;
            });
            state.notification = notification;

            if (PROPERTY_API)
                source.addNotification(notification);
            else
                source.showNotification(notification);
        } catch (e) {
            console.error(`${this._extension.metadata.name}: cannot show notification: ${e}`);
        }
    }

    _ensureSource() {
        if (this._source)
            return this._source;

        let title = this._extension.metadata.name;
        let icon = this._fileIcon(SOURCE_ICON);
        let source;
        if (PROPERTY_API) {
            source = new MessageTray.Source({title, icon});
        } else {
            source = new MessageTray.Source(title, null);
            // 45 builds the source icon from getIcon(), which only knows themed icon names
            source.getIcon = () => icon;
        }

        source.connect('destroy', () => {
            if (this._source === source)
                this._source = null;
        });
        Main.messageTray.add(source);
        this._source = source;
        return source;
    }

    _fileIcon(name) {
        return new Gio.FileIcon({file: Gio.File.new_for_path(this._extension.path + ICON_DIR + name)});
    }

    destroy() {
        this._settings.disconnectObject(this);
        this._source?.destroy(MessageTray.NotificationDestroyedReason.SOURCE_CLOSED);
        this._source = null;
        this._states = null;
        this._settings = null;
        this._extension = null;
    }
}
