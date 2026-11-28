/* gjs -m tools/tests/memory-guard.test.js
   Sensors._queryMemory keeps one /proc/meminfo read in flight, so readings arrive in order. */
import GLib from 'gi://GLib';

import {Sensors} from '../../sensors.js';
import {File} from '../../helpers/file.js';
import {equal, finish, testAsync} from './assert.js';

const queryMemory = Sensors.prototype._queryMemory;
const realRead = File.prototype.read;

function stub(onValue) {
    return {
        _memoryReadPending: false,
        _returnValue(callback, label, value, type, format) {
            onValue(label, value, type, format);
            callback(label, value, type, format);
        },
    };
}

// Yield to the main loop (and promise jobs) for `ms`.
function wait(ms) {
    return new Promise(resolve => GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
        resolve();
        return GLib.SOURCE_REMOVE;
    }));
}

async function waitUntil(done, timeoutMs = 3000) {
    let deadline = GLib.get_monotonic_time() + timeoutMs * 1000;
    while (!done()) {
        if (GLib.get_monotonic_time() > deadline)
            throw new Error('timed out');
        await wait(5);
    }
}

// Replace File.read (the module instance sensors.js uses) with reads the test settles by hand.
function controlledReads() {
    let reads = [];
    File.prototype.read = function () {
        let read = {path: this.file.get_path()};
        read.promise = new Promise((resolve, reject) => Object.assign(read, {resolve, reject}));
        reads.push(read);
        return read.promise;
    };
    return reads;
}

const meminfo = usedPercent => `MemTotal: 1000 kB\nMemAvailable: ${1000 - usedPercent * 10} kB\nMemFree: 1 kB\n`;

async function withControlledReads(fn) {
    try {
        await fn(controlledReads());
    } finally {
        File.prototype.read = realRead;
    }
}

await testAsync('real read: overlapping calls deliver one batch; the next call reads again', async () => {
    let usage = [];
    let self = stub((label, value) => {
        if (label === 'Usage')
            usage.push(value);
    });

    queryMemory.call(self, () => {});
    equal(Boolean(self._memoryReadPending), true, 'pending after first call');
    queryMemory.call(self, () => {}); // overlapping refresh: skipped
    queryMemory.call(self, () => {});

    await waitUntil(() => !self._memoryReadPending);
    await wait(200); // let any (wrongly) started extra reads complete too
    equal(usage.length, 1, 'one Usage reading for three overlapping calls');
    equal(usage[0] >= 0 && usage[0] <= 1, true, 'usage is a fraction');

    queryMemory.call(self, () => {});
    await waitUntil(() => usage.length === 2);
    equal(self._memoryReadPending, false, 'released after second read');
});

await testAsync('guard is held through delivery: a refresh from inside a callback starts no read', async () => {
    await withControlledReads(async reads => {
        let pendingSeen = [];
        let self = stub(label => {
            if (label === 'Usage') {
                queryMemory.call(self, () => {});
                pendingSeen.push(Boolean(self._memoryReadPending));
            }
        });
        queryMemory.call(self, () => {});
        reads[0].resolve(meminfo(50));
        await wait(20);
        equal(reads.length, 1, 'reentrant refresh started no second read');
        equal(pendingSeen, [true], 'guard still held during delivery');
        equal(self._memoryReadPending, false, 'released after delivery');
    });
});

await testAsync('reentrant refresh then a thrown callback leaves no second read and no stale release', async () => {
    await withControlledReads(async reads => {
        let delivered = [];
        let first = true;
        let self = stub((label, value) => {
            if (label !== 'Usage')
                return;
            if (first) {
                first = false;
                queryMemory.call(self, () => {}); // refresh from inside delivery: must be skipped
                throw new Error('simulated callback failure');
            }
            delivered.push(Math.round(value * 100));
        });

        queryMemory.call(self, () => {}); // read A
        reads[0].resolve(meminfo(95));
        await wait(20);
        equal(reads.length, 1, 'no read B started during the failing delivery');
        equal(self._memoryReadPending, false, 'A released its own guard once');

        queryMemory.call(self, () => {}); // read C
        equal(reads.length, 2);
        queryMemory.call(self, () => {}); // overlapping refresh while C is pending: skipped
        equal(reads.length, 2, 'only one read outstanding');
        reads[1].resolve(meminfo(70));
        await wait(20);
        equal(delivered, [70], 'C delivered once, nothing older after it');
        equal(self._memoryReadPending, false);
    });
});

await testAsync('a genuine I/O rejection releases the guard; the next call reads again', async () => {
    await withControlledReads(async reads => {
        let delivered = [];
        let self = stub((label, value) => {
            if (label === 'Usage')
                delivered.push(Math.round(value * 100));
        });

        queryMemory.call(self, () => {});
        equal(reads[0].path, '/proc/meminfo');
        reads[0].reject('No such file or directory');
        await wait(20);
        equal(self._memoryReadPending, false, 'released after rejection');
        equal(delivered, []);

        queryMemory.call(self, () => {});
        equal(reads.length, 2, 'next refresh reads again');
        reads[1].resolve(meminfo(42));
        await wait(20);
        equal(delivered, [42]);
    });
});

await testAsync('readings arrive in the order the reads were started', async () => {
    await withControlledReads(async reads => {
        let delivered = [];
        let self = stub((label, value) => {
            if (label === 'Usage')
                delivered.push(Math.round(value * 100));
        });
        for (let used of [95, 70, 81]) {
            queryMemory.call(self, () => {});
            queryMemory.call(self, () => {}); // overlap: skipped
            reads[reads.length - 1].resolve(meminfo(used));
            await wait(10);
        }
        equal(reads.length, 3, 'one read per settled refresh');
        equal(delivered, [95, 70, 81]);
    });
});

finish();
