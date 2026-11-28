/* gjs -m tools/tests/nvidia-smi.test.js
   Sensors' nvidia-smi children, with a fake nvidia-smi on PATH: a read or a GPU-count probe that finishes after
   destroy() or after the process was replaced starts no child and leaves the current one and its count alone. */
import GLib from 'gi://GLib';

import {Sensors} from '../../sensors.js';
import {SubProcess} from '../../helpers/subprocess.js';
import {equal, finish, testAsync} from './assert.js';

const dir = GLib.dir_make_tmp('vitals-nvidia-XXXXXX');
const LINE = 'NVIDIA Test, 30, 50, 60, 8000, 1000, 100, 6900, 10, 5, 0, 0, 1500, 7000, 1200, 50.0, 48.0, 4, 16';

// The looping process records its pid and sleeps. A count probe (--query-gpu=name) records its pid,
// waits for the delay in probe-N and prints that many GPUs (N counts the probes started).
GLib.file_set_contents(`${dir}/nvidia-smi`, `#!/bin/bash
if [ "$1" = "--query-gpu=name" ]; then
    n=$(( $(cat "${dir}/probe-count" 2>/dev/null || echo 0) + 1 ))
    echo "$n" > "${dir}/probe-count"
    echo $$ >> "${dir}/probe-pids"
    read -r delay gpus < "${dir}/probe-$n"
    sleep "$delay" > /dev/null 2>&1 < /dev/null & wait $!
    for i in $(seq "$gpus"); do echo "GPU $i"; done
    exit 0
fi
echo $$ >> "${dir}/loop-pids"
exec sleep 30
`);
GLib.spawn_command_line_sync(`chmod +x ${dir}/nvidia-smi`);
GLib.setenv('PATH', `${dir}:${GLib.getenv('PATH')}`, true);

const realRead = SubProcess.prototype.read;

function wait(ms) {
    return new Promise(resolve => GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
        resolve();
        return GLib.SOURCE_REMOVE;
    }));
}

function pids(name) {
    try {
        let [, bytes] = GLib.file_get_contents(`${dir}/${name}`);
        return new TextDecoder().decode(bytes).trim().split('\n').filter(Boolean).map(Number);
    } catch (e) {
        return [];
    }
}

// Pid of the looping process the instance owns now.
function current(s) {
    return Number(s._nvidia_smi_process.sub_process.get_identifier());
}

// Looping processes that were started but are not in `known` (a pid is written once the script runs).
function unknownLoops(known) {
    return pids('loop-pids').filter(pid => !known.includes(pid));
}

function alive(pid) {
    return GLib.file_test(`/proc/${pid}`, GLib.FileTest.EXISTS);
}

// Wait until no pid in the list is alive any more (Gio.Subprocess reaps exited children).
async function allGone(list) {
    for (let i = 0; i < 50 && list.some(alive); i++)
        await wait(100);
    return list.filter(alive);
}

function reset(probes) {
    for (let name of ['probe-count', 'probe-pids', 'loop-pids'])
        GLib.unlink(`${dir}/${name}`);
    probes.forEach((probe, i) => GLib.file_set_contents(`${dir}/probe-${i + 1}`, probe));
}

// Reads of the looping process, settled by the test.
function controlledReads() {
    let reads = [];
    SubProcess.prototype.read = function () {
        let read = {};
        read.promise = new Promise((resolve, reject) => Object.assign(read, {resolve, reject}));
        reads.push(read);
        return read.promise;
    };
    return reads;
}

function sensors() {
    let settings = {
        connect: () => 1,
        disconnect: () => {},
        get_boolean: key => key === 'show-gpu',
        get_int: key => (key === 'update-time' ? 5 : 0),
        get_string: () => '/',
    };
    return new Sensors(settings, {gpu: {icon: 'gpu-symbolic.svg'}}, s => s);
}

async function scenario(name, probes, fn) {
    await testAsync(name, async () => {
        reset(probes);
        let reads = controlledReads();
        let s = sensors();
        try {
            await fn(s, reads);
        } finally {
            SubProcess.prototype.read = realRead;
            s.destroy();
            equal(await allGone([...pids('loop-pids'), ...pids('probe-pids')]), [], 'children left after the test');
            equal(s._nvidia_smi_process, null, 'process after the test');
        }
    });
}

for (let outcome of ['success', 'failure']) {
    let settle = read => (outcome === 'success' ? read.resolve([LINE]) : read.reject('read failed'));

    await scenario(`a read that ends in ${outcome} after destroy() starts no child`, ['0 1'], async (s, reads) => {
        s._reconfigureNvidiaSmiProcess();
        let first = current(s);
        s._queryGpu(() => {});
        s.destroy();
        settle(reads[0]);
        await wait(300);

        equal(s._nvidia_smi_process, null, 'process after destroy');
        equal(unknownLoops([first]), [], 'looping processes started after destroy()');
        equal(await allGone([first]), [], 'looping process alive');
    });

    await scenario(`a stale read that ends in ${outcome} leaves the replacement alone`, ['0 1', '0 1'], async (s, reads) => {
        s._reconfigureNvidiaSmiProcess();
        let first = current(s);
        s._queryGpu(() => {});
        s._reconfigureNvidiaSmiProcess();
        let replacement = s._nvidia_smi_process;
        let second = current(s);
        settle(reads[0]);
        await wait(300);

        equal(s._nvidia_smi_process === replacement, true, 'replacement still current');
        equal(unknownLoops([first, second]), [], 'extra looping processes');
        equal(await allGone([first]), [], 'replaced process alive');
        equal(alive(second), true, 'replacement alive');
    });
}

await scenario('a GPU-count probe still running at destroy() is stopped and sets nothing', ['1.5 2'], async s => {
    s._reconfigureNvidiaSmiProcess();
    await wait(200);
    s.destroy();
    equal(s._nvidia_gpu_count_process ?? null, null, 'probe after destroy');
    equal(await allGone(pids('probe-pids')), [], 'probes alive');
    await wait(1700);
    equal(s._nvidia_gpu_count, 1, 'GPU count');
});

await scenario('an older GPU-count probe cannot overwrite the replacement\'s count', ['1.5 2', '0.2 3'], async s => {
    s._reconfigureNvidiaSmiProcess();
    await wait(200);
    s._reconfigureNvidiaSmiProcess();
    await wait(2000);
    equal(s._nvidia_gpu_count, 3, 'GPU count');
    equal(s._nvidia_gpu_count_process ?? null, null, 'finished probe still owned');
});

for (let name of ['nvidia-smi', 'probe-1', 'probe-2', 'probe-count', 'probe-pids', 'loop-pids'])
    GLib.unlink(`${dir}/${name}`);
GLib.rmdir(dir);
finish();
