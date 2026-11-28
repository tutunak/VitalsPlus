// SPDX-License-Identifier: GPL-2.0-or-later
// Copyright (c) 2026 Dmitrii Kotov (tutunak)

/* Threshold notification core shared by the shell notifier, prefs and tests.
   No toolkit imports: this module must load in both processes and in plain gjs. */

import {sanitizeAndSortColorEntries} from './colors.js';

export const Level = {
    NONE: 0,
    WARNING: 1,
    CRITICAL: 2,
};

// Values of the <prefix>-source setting.
export const ThresholdSource = {
    COLORS: 0,
    CUSTOM: 1,
};

const DEFAULT_WARNING = 80;
const DEFAULT_CRITICAL = 90;

// Alarm levels from threshold color rules for one sensor, with the same precedence as
// getUsageColor: rules for sensorKey if any exist, otherwise the group-wide rules.
// Only thresholds in (0, max] can fire; <= 0 is a base color, > max is unreachable.
// Duplicates are kept, so two equal top entries give warning == critical (critical only).
// Returns {warning, critical} (warning may be null) or null when nothing usable is left.
export function colorThresholds(colors, sensorKey, max) {
    let entries = sanitizeAndSortColorEntries(Array.isArray(colors) ? colors : []);

    let specific = sensorKey ? entries.filter(entry => entry.sensorKey === sensorKey) : [];
    let applicable = specific.length > 0 ? specific : entries.filter(entry => !entry.sensorKey);

    let thresholds = applicable
        .map(entry => entry.threshold)
        .filter(threshold => threshold > 0 && threshold <= max);

    if (thresholds.length === 0)
        return null;

    let critical = thresholds[thresholds.length - 1];
    let warning = thresholds.length > 1 ? thresholds[thresholds.length - 2] : null;
    return normalizeThresholds(warning, critical);
}

function normalizeThresholds(warning, critical) {
    if (!Number.isFinite(warning) || warning >= critical)
        warning = null;
    return {warning, critical};
}

// Thresholds in effect for one watched sensor.
// origin: 'colors' (from color rules), 'custom' (custom values chosen),
// 'fallback' (color source chosen but no usable color rule, custom values used).
export function effectiveThresholds({source, colors, warning, critical, sensorKey, max}) {
    if (source !== ThresholdSource.CUSTOM) {
        let fromColors = colorThresholds(colors, sensorKey, max);
        if (fromColors)
            return {...fromColors, origin: 'colors'};
    }

    let customWarning = Number.isFinite(warning) ? warning : DEFAULT_WARNING;
    let customCritical = Number.isFinite(critical) ? critical : DEFAULT_CRITICAL;
    let origin = source === ThresholdSource.CUSTOM ? 'custom' : 'fallback';
    return {...normalizeThresholds(customWarning, customCritical), origin};
}

function thresholdFor(thresholds, level) {
    if (!thresholds)
        return null;
    if (level === Level.CRITICAL)
        return Number.isFinite(thresholds.critical) ? thresholds.critical : null;
    if (level === Level.WARNING)
        return Number.isFinite(thresholds.warning) ? thresholds.warning : null;
    return null;
}

// Highest level whose (threshold - offset) <= value, or NONE.
function levelFor(thresholds, value, offset = 0) {
    for (let level of [Level.CRITICAL, Level.WARNING]) {
        let threshold = thresholdFor(thresholds, level);
        if (threshold !== null && value >= threshold - offset)
            return level;
    }
    return Level.NONE;
}

// Per-sensor level with hysteresis: notify once when a reading rises into a higher level,
// drop silently only once the reading is `margin` below the current level's threshold.
export class LevelTracker {
    constructor(margin) {
        this._margin = Number.isFinite(margin) && margin >= 0 ? margin : 0;
        this.reset(null);
    }

    get level() {
        return this._level;
    }

    get thresholds() {
        return this._thresholds;
    }

    reset(thresholds) {
        this._thresholds = thresholds || null;
        this._level = Level.NONE;
    }

    // Returns the level to notify for, or Level.NONE when nothing should be sent.
    update(value) {
        if (!Number.isFinite(value) || !this._thresholds)
            return Level.NONE;

        let target = levelFor(this._thresholds, value);
        if (target > this._level) {
            this._level = target;
            return target;
        }

        if (target < this._level) {
            let current = thresholdFor(this._thresholds, this._level);
            if (current === null || value < current - this._margin)
                this._level = levelFor(this._thresholds, value, this._margin);
        }

        return Level.NONE;
    }
}

// Threshold as configured: 79.9 -> '79.9', 80 -> '80'.
export function formatThreshold(threshold) {
    return String(threshold);
}

// Usage as a whole percent.
export function formatUsage(percent) {
    return Math.round(percent);
}

// Closed-menu query filter plus the sensors that notifications watch.
// null means "everything" (menu open) and stays null.
export function withWatchedKeys(wantedKeys, watchedKeys) {
    if (!wantedKeys)
        return null;

    let merged = new Set(wantedKeys);
    for (let key of watchedKeys || [])
        merged.add(key);
    return merged;
}
