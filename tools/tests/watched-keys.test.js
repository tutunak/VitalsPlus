/* gjs -m tools/tests/watched-keys.test.js
   With the menu closed, sensors watched by notifications are read even when not pinned,
   while unrelated unpinned sensors stay filtered. */
import GLib from 'gi://GLib';

import {Sensors} from '../../sensors.js';
import {withWatchedKeys} from '../../helpers/notify.js';
import {equal, finish, testAsync} from './assert.js';

const queryTempVoltFan = Sensors.prototype._queryTempVoltFan;

const dir = GLib.dir_make_tmp('vitals-watched-XXXXXX');
function tempFile(name, contents) {
    let path = GLib.build_filenamev([dir, name]);
    GLib.file_set_contents(path, contents);
    return path;
}

const sensors = {
    temperature: {
        'watched': {format: 'temp', path: tempFile('watched', '45000\n')},
        'other': {format: 'temp', path: tempFile('other', '50000\n')},
    },
};

// Yield to the main loop (and promise jobs) for `ms`.
function wait(ms) {
    return new Promise(resolve => GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
        resolve();
        return GLib.SOURCE_REMOVE;
    }));
}

async function readLabels(wantedKeys) {
    let labels = [];
    // a fresh stub per call, so a late read cannot land in another case
    let self = {_tempVoltFanSensors: sensors, _returnValue: (callback, label) => labels.push(label)};
    queryTempVoltFan.call(self, () => {}, 'temperature', wantedKeys);
    await wait(300);
    return labels.slice().sort();
}

await testAsync('unpinned watched sensor is read with the menu closed; others stay filtered', async () => {
    let wanted = withWatchedKeys(new Set(), ['_temperature_watched_']);
    equal(await readLabels(wanted), ['watched']);
});

await testAsync('without the watched keys nothing unpinned is read', async () => {
    equal(await readLabels(new Set()), []);
});

await testAsync('menu open (null) still reads everything', async () => {
    equal(await readLabels(withWatchedKeys(null, ['_temperature_watched_'])), ['other', 'watched']);
});

for (let name of ['watched', 'other'])
    GLib.unlink(GLib.build_filenamev([dir, name]));
GLib.rmdir(dir);

finish();
