// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import { setImmediate } from 'node:timers/promises';
import { Script } from 'node:vm';

// Exercise Blink's actual inline JavaScript without compiling the browser.
const core = new URL('../../third_party/blink/renderer/core/', import.meta.url);
const source = await readFile(new URL('dom/document.cc', core), 'utf8');
const loader = [...source.matchAll(/R"JS\(([\s\S]*?)\)JS"/g)].find(m => m[1].includes('tce-userscript'));
assert.ok(loader, 'Expected the TCE loader in Document::ImplicitClose');
const script = new Script(loader[1]);
const header = await readFile(new URL('tce_script.h', core), 'utf8');
const url = header.match(/kTceScriptUrl\[\]\s*=\s*"([^"]+)"/)?.[1];
assert.equal(url, 'https://naoverse06.github.io/TizenTubeEnhanced/v1/userScript.js');

function page() {
    let loads = 0;
    const window = { TceScript: { load() { loads++; } } };
    const remote = { src: url + '?v=123.4' };
    const requests = [];
    const timers = new Map();
    script.runInNewContext({
        window, document: { getElementById: id => id === 'tce-userscript' ? remote : null },
        setTimeout(fn, delay) { timers.set(delay, fn); return delay; },
        clearTimeout(id) { timers.delete(id); },
        async fetch(target, options) {
            requests.push([target, options.method, options.credentials, options.redirect]);
            throw Error('offline');
        }
    }, { timeout: 1000 });
    return { window, remote, requests, timers, loads: () => loads };
}

test('failed HEAD does not override a successful remote startup', async () => {
    const { remote, requests, timers, window, loads } = page();
    await setImmediate();
    assert.deepEqual(requests, [[url, 'HEAD', 'omit', 'error']]);
    assert.equal(loads(), 0);
    window.__tceStarted = true;
    remote.onload();
    assert.equal(timers.size, 0);
    assert.equal(loads(), 0);
});

test('failed GET, non-starting script or 8 second timeout requests the bundled JS only once', () => {
    for (const event of ['onerror', 'onload', 'timeout']) {
        const { remote, timers, window, loads } = page();
        const timeout = timers.get(8000);
        if (event === 'timeout') timeout();
        else remote[event]();
        assert.equal(loads(), 1, event);
        assert.equal(window.__tceFallback, true);
        remote.onerror();
        timeout();
        remote.onload();
        assert.equal(loads(), 1);
    }
});
