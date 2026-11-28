/* gjs -m tools/tests/notify.test.js */
import {
    Level,
    LevelTracker,
    ThresholdSource,
    colorThresholds,
    effectiveThresholds,
    formatThreshold,
    formatUsage,
    withWatchedKeys,
} from '../../helpers/notify.js';
import {equal, finish, test} from './assert.js';

const KEY = '_memory_usage_';
const RED = '224 27 36';

function colors(...entries) {
    return entries.map(([t, sensor]) => `${t} ${RED}${sensor ? ` sensor:${sensor}` : ''}`);
}

function fromColors(entries, opts = {}) {
    return effectiveThresholds({
        source: ThresholdSource.COLORS, colors: entries, warning: 80, critical: 90,
        sensorKey: KEY, max: 100, ...opts,
    });
}

// Feed readings, return the levels notified (NONE results dropped).
function run(tracker, values) {
    return values.map(v => tracker.update(v)).filter(l => l !== Level.NONE);
}

function tracker(warning, critical, margin = 5) {
    let t = new LevelTracker(margin);
    t.reset({warning, critical});
    return t;
}

// --- colour derivation -------------------------------------------------------------

test('colors: two highest group-wide entries are warning and critical', () => {
    equal(fromColors(colors([0], [50], [70], [90])), {warning: 70, critical: 90, origin: 'colors'});
});

test('colors: sensor-specific entries take precedence over group-wide ones', () => {
    let entries = colors([60], [95], [70, KEY], [85, KEY], [99, '_memory_swap_usage_']);
    equal(fromColors(entries), {warning: 70, critical: 85, origin: 'colors'});
});

test('colors: precedence is applied before the reachability filter (unreachable specific -> fallback)', () => {
    let entries = colors([70], [90], [0, KEY], [110, KEY]);
    equal(fromColors(entries), {warning: 80, critical: 90, origin: 'fallback'});
});

test('colors: other sensors\' entries are ignored', () => {
    equal(fromColors(colors([75, '_memory_swap_usage_'])), {warning: 80, critical: 90, origin: 'fallback'});
});

test('colors: base entry <= 0 is ignored', () => {
    equal(fromColors(colors([0], [-5], [85])), {warning: null, critical: 85, origin: 'colors'});
});

test('colors: one entry gives critical only', () => {
    equal(fromColors(colors([75])), {warning: null, critical: 75, origin: 'colors'});
});

test('colors: none falls back to the custom values', () => {
    equal(fromColors([], {warning: 60, critical: 95}), {warning: 60, critical: 95, origin: 'fallback'});
});

test('colors: only unreachable entries (0 and 110) fall back to the custom values', () => {
    equal(fromColors(colors([0], [110])), {warning: 80, critical: 90, origin: 'fallback'});
});

test('colors: 100 is reachable, 100.5 is not', () => {
    equal(colorThresholds(colors([100], [100.5]), KEY, 100), {warning: null, critical: 100});
});

test('colors: fractional thresholds are kept as configured', () => {
    equal(fromColors(colors([79.9], [92.5])), {warning: 79.9, critical: 92.5, origin: 'colors'});
});

test('colors: duplicates are kept (70/90/90 -> critical only at 90)', () => {
    let t = fromColors(colors([70], [90], [90]));
    equal(t, {warning: null, critical: 90, origin: 'colors'});
    let tr = new LevelTracker(5);
    tr.reset(t);
    equal(run(tr, [80]), [], 'quiet at 80');
    equal(run(tr, [90]), [Level.CRITICAL], 'critical at 90');
});

test('colors: 70/90 -> warning 70, critical 90', () => {
    equal(fromColors(colors([70], [90])), {warning: 70, critical: 90, origin: 'colors'});
});

test('colors: bad input never throws', () => {
    equal(fromColors(null), {warning: 80, critical: 90, origin: 'fallback'});
    equal(fromColors('70 1 2 3'), {warning: 80, critical: 90, origin: 'fallback'});
    equal(fromColors(['garbage', '', 'NaN 1 2 3', '50 1 2', 42, null]), {warning: 80, critical: 90, origin: 'fallback'});
    equal(colorThresholds(undefined, null, 100), null);
});

// --- custom mode and warning >= critical ------------------------------------------

test('custom: uses the custom values even when colors exist', () => {
    let t = effectiveThresholds({source: ThresholdSource.CUSTOM, colors: colors([50], [60]),
        warning: 75, critical: 88, sensorKey: KEY, max: 100});
    equal(t, {warning: 75, critical: 88, origin: 'custom'});
});

test('custom: warning >= critical is ignored (critical only)', () => {
    let base = {source: ThresholdSource.CUSTOM, colors: [], sensorKey: KEY, max: 100};
    equal(effectiveThresholds({...base, warning: 90, critical: 90}), {warning: null, critical: 90, origin: 'custom'});
    equal(effectiveThresholds({...base, warning: 95, critical: 90}), {warning: null, critical: 90, origin: 'custom'});
});

test('custom: non-finite values use the defaults', () => {
    let t = effectiveThresholds({source: ThresholdSource.CUSTOM, colors: [], warning: NaN, critical: undefined,
        sensorKey: KEY, max: 100});
    equal(t, {warning: 80, critical: 90, origin: 'custom'});
});

// --- level tracker -----------------------------------------------------------------

test('tracker: rise to warning notifies once', () => {
    equal(run(tracker(80, 90), [50, 79, 80, 82, 85]), [Level.WARNING]);
});

test('tracker: warning -> critical notifies critical', () => {
    equal(run(tracker(80, 90), [81, 91, 95]), [Level.WARNING, Level.CRITICAL]);
});

test('tracker: straight to critical sends one notification', () => {
    equal(run(tracker(80, 90), [10, 97]), [Level.CRITICAL]);
});

test('tracker: first reading above warning notifies at once', () => {
    equal(run(tracker(80, 90), [83]), [Level.WARNING]);
});

test('tracker: hovering +-2 around a threshold does not repeat', () => {
    equal(run(tracker(80, 90), [80, 78, 82, 78, 81, 79, 82]), [Level.WARNING]);
    equal(run(tracker(80, 90), [90, 88, 92, 88, 91]), [Level.CRITICAL]);
});

test('tracker: drop below the margin then rise notifies again', () => {
    equal(run(tracker(80, 90), [81, 76, 81]), [Level.WARNING], 'not below 75: no repeat');
    equal(run(tracker(80, 90), [81, 74, 81]), [Level.WARNING, Level.WARNING], 'below 75: repeat');
});

test('tracker: critical -> warning downgrade is silent, then critical again notifies', () => {
    let t = tracker(80, 90);
    equal(run(t, [92]), [Level.CRITICAL]);
    equal(run(t, [86]), [], 'within margin');
    equal(t.level, Level.CRITICAL);
    equal(run(t, [84]), [], 'below 85: silent downgrade');
    equal(t.level, Level.WARNING);
    equal(run(t, [90]), [Level.CRITICAL]);
});

test('tracker: drop from critical far down lands on none', () => {
    let t = tracker(80, 90);
    run(t, [95]);
    run(t, [40]);
    equal(t.level, Level.NONE);
    equal(run(t, [81]), [Level.WARNING]);
});

test('tracker: critical only (no warning)', () => {
    let t = tracker(null, 90);
    equal(run(t, [80, 89, 90, 87, 86, 84, 91]), [Level.CRITICAL, Level.CRITICAL]);
});

test('tracker: reset lets the next reading notify again', () => {
    let t = tracker(80, 90);
    equal(run(t, [95]), [Level.CRITICAL]);
    t.reset({warning: 80, critical: 90});
    equal(t.level, Level.NONE);
    equal(run(t, [95]), [Level.CRITICAL]);
});

test('tracker: non-finite readings and missing thresholds are ignored', () => {
    let t = tracker(80, 90);
    equal(run(t, [NaN, Infinity, undefined]), []);
    equal(t.level, Level.NONE);
    let empty = new LevelTracker(5);
    equal(run(empty, [99]), []);
});

// --- formatting and query keys -----------------------------------------------------

test('format: threshold shown as configured, usage as whole percent', () => {
    equal(formatThreshold(79.9), '79.9');
    equal(formatThreshold(80), '80');
    equal(formatUsage(79.95), 80);
    equal(formatUsage(91.2), 91);
});

test('withWatchedKeys: null stays null, sets are merged without mutating the input', () => {
    equal(withWatchedKeys(null, ['_memory_usage_']), null);
    let wanted = new Set(['_a_']);
    let merged = withWatchedKeys(wanted, ['_w_']);
    equal([...merged].sort(), ['_a_', '_w_']);
    equal([...wanted], ['_a_']);
    equal([...withWatchedKeys(new Set(), [])], []);
});

finish();
