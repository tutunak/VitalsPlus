/* gjs -m tools/tests/memory-guard.test.js
   Sensors._queryMemory keeps one /proc/meminfo read in flight, so readings arrive in order. */
import GLib from 'gi://GLib';

import {Sensors} from '../../sensors.js';
import {equal, finish, testAsync} from './assert.js';

const queryMemory = Sensors.prototype._queryMemory;

function stub(onValue) {
    return {
        _memoryReadPending: false,
        _returnValue(callback, label, value, type, format) {
            onValue(label, value, type, format);
            callback(label, value, type, format);
        },
    };
}

// Spin the default main context until `done()` or a timeout.
function iterateUntil(done, timeoutMs = 3000) {
    let deadline = GLib.get_monotonic_time() + timeoutMs * 1000;
    let context = GLib.MainContext.default();
    return new Promise((resolve, reject) => {
        let step = () => {
            while (context.pending())
                context.iteration(false);
            if (done())
                return resolve();
            if (GLib.get_monotonic_time() > deadline)
                return reject(new Error('timed out waiting for readings'));
            GLib.timeout_add(GLib.PRIORITY_DEFAULT, 5, () => {
                step();
                return GLib.SOURCE_REMOVE;
            });
        };
        step();
    });
}

await testAsync('overlapping calls deliver one batch; the next call reads again', async () => {
    let usage = [];
    let self = stub((label, value) => {
        if (label === 'Usage')
            usage.push(value);
    });
    let callback = () => {};

    queryMemory.call(self, callback);
    equal(self._memoryReadPending, true, 'pending after first call');
    queryMemory.call(self, callback); // overlapping refresh: skipped
    queryMemory.call(self, callback);

    await iterateUntil(() => !self._memoryReadPending);
    // let any (wrongly) started extra reads complete too
    await iterateUntil(() => false, 200).catch(() => {});
    equal(usage.length, 1, 'one Usage reading for three overlapping calls');
    equal(usage[0] >= 0 && usage[0] <= 1, true, 'usage is a fraction');

    queryMemory.call(self, callback);
    await iterateUntil(() => usage.length === 2);
    equal(self._memoryReadPending, false, 'flag cleared after second read');
});

await testAsync('a failure while delivering clears the flag; the next call reads again', async () => {
    let calls = 0;
    let usage = 0;
    let self = stub(label => {
        calls++;
        if (calls === 1)
            throw new Error('simulated failure');
        if (label === 'Usage')
            usage++;
    });

    queryMemory.call(self, () => {});
    await iterateUntil(() => !self._memoryReadPending);
    equal(usage, 0, 'failed batch delivered no Usage reading');

    queryMemory.call(self, () => {});
    await iterateUntil(() => usage === 1);
    equal(self._memoryReadPending, false);
});

finish();
