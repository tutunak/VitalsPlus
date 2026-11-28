/* gjs -m tools/tests/public-ip.test.js
   Sensors._refreshIPAddress: provider 1 is MyIP.com, every other value (0, a removed service, included) is ipify,
   and a lookup that is no longer the latest or no longer for the selected provider reports nothing. */
import GLib from 'gi://GLib';

import {Sensors} from '../../sensors.js';
import {File} from '../../helpers/file.js';
import {equal, finish, testAsync} from './assert.js';

const refresh = Sensors.prototype._refreshIPAddress;
const realRead = File.prototype.read;

function wait(ms) {
    return new Promise(resolve => GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
        resolve();
        return GLib.SOURCE_REMOVE;
    }));
}

// Reads the test settles by hand, keyed by request order.
function controlledReads() {
    let reads = [];
    File.prototype.read = function () {
        let read = {url: this.file.get_uri()};
        read.promise = new Promise((resolve, reject) => Object.assign(read, {resolve, reject}));
        reads.push(read);
        return read.promise;
    };
    return reads;
}

function stub(provider, showFlag = true) {
    let self = {
        provider,
        returned: [],
        _publicIpLookup: 0,
        _settings: {
            get_int: key => (key === 'network-public-ip-provider' ? self.provider : 0),
            get_boolean: () => showFlag,
        },
        _returnValue(callback, label, value, type, format) {
            self.returned.push([label, value, type, format]);
            callback(label, value, type, format);
        },
    };
    return self;
}

async function withReads(fn) {
    try {
        await fn(controlledReads());
    } finally {
        File.prototype.read = realRead;
    }
}

const myip = (ip, cc) => JSON.stringify({ip, country: 'Somewhere', cc});
const ipify = ip => JSON.stringify({ip});

await testAsync('provider 1 reads MyIP.com and returns its country flag', async () => {
    await withReads(async reads => {
        let self = stub(1);
        refresh.call(self, () => {});
        equal(reads.map(r => r.url), ['https://api.myip.com'], 'url');
        reads[0].resolve(myip('203.0.113.5', 'DE'));
        await wait(20);
        equal(self.returned, [['Public IP', '203.0.113.5', 'network-de', 'string']], 'returned');
    });
});

await testAsync('providers 2, 0 and an unknown value read ipify and never return a flag', async () => {
    for (let provider of [2, 0, 7, -1]) {
        await withReads(async reads => {
            let self = stub(provider);
            refresh.call(self, () => {});
            equal(reads.map(r => r.url), ['https://api.ipify.org?format=json'], `url for ${provider}`);
            // an answer shaped like the removed service's must not be parsed for a country
            reads[0].resolve(JSON.stringify({ip: '198.51.100.9', IPv4: '10.0.0.1', countryCode: 'US', cc: 'US'}));
            await wait(20);
            equal(self.returned, [['Public IP', '198.51.100.9', 'network', 'string']], `returned for ${provider}`);
        });
    }
});

await testAsync('MyIP.com answer with an unknown country (XX) or no flag setting returns the generic type', async () => {
    await withReads(async reads => {
        let self = stub(1);
        refresh.call(self, () => {});
        reads[0].resolve(myip('203.0.113.5', 'XX'));
        let noFlag = stub(1, false);
        refresh.call(noFlag, () => {});
        reads[1].resolve(myip('203.0.113.6', 'FR'));
        await wait(20);
        equal(self.returned[0][2], 'network', 'XX');
        equal(noFlag.returned[0][2], 'network', 'flag setting off');
    });
});

await testAsync('saved value 2, late flagged MyIP.com answer, then ipify with the same address: no flag', async () => {
    await withReads(async reads => {
        let self = stub(1);
        refresh.call(self, () => {});        // MyIP.com lookup in flight
        self.provider = 2;                   // switch to ipify
        refresh.call(self, () => {});        // ipify lookup
        reads[0].resolve(myip('203.0.113.5', 'DE')); // late, flagged
        await wait(20);
        equal(self.returned, [], 'late MyIP.com answer dropped');
        reads[1].resolve(ipify('203.0.113.5'));
        await wait(20);
        equal(self.returned, [['Public IP', '203.0.113.5', 'network', 'string']], 'ipify answer is the only one');
    });
});

await testAsync('a MyIP.com answer that arrives after a switch, before any new lookup starts, is dropped', async () => {
    await withReads(async reads => {
        let self = stub(1);
        refresh.call(self, () => {});
        self.provider = 2;
        reads[0].resolve(myip('203.0.113.5', 'DE'));
        await wait(20);
        equal(self.returned, [], 'dropped');
    });
});

await testAsync('an older lookup finishing after a newer one reports nothing', async () => {
    await withReads(async reads => {
        let self = stub(2);
        refresh.call(self, () => {});
        refresh.call(self, () => {});
        reads[1].resolve(ipify('198.51.100.2'));
        await wait(20);
        reads[0].resolve(ipify('198.51.100.1'));
        await wait(20);
        equal(self.returned, [['Public IP', '198.51.100.2', 'network', 'string']], 'only the latest');
    });
});

finish();
