/* Minimal test helpers for plain `gjs -m` tests (no framework). */
import system from 'system';

let failures = 0;
let passes = 0;

export function test(name, fn) {
    try {
        fn();
        passes++;
        print(`ok   ${name}`);
    } catch (e) {
        failures++;
        print(`FAIL ${name}\n     ${e.message}`);
    }
}

export async function testAsync(name, fn) {
    try {
        await fn();
        passes++;
        print(`ok   ${name}`);
    } catch (e) {
        failures++;
        print(`FAIL ${name}\n     ${e.message}`);
    }
}

export function equal(actual, expected, what = '') {
    let a = JSON.stringify(actual);
    let e = JSON.stringify(expected);
    if (a !== e)
        throw new Error(`${what ? what + ': ' : ''}expected ${e}, got ${a}`);
}

export function finish() {
    print(`\n${passes} passed, ${failures} failed`);
    system.exit(failures ? 1 : 0);
}
