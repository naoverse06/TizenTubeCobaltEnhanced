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

function page(version = '1.0.0') {
    let loads = 0;
    const window = {
        h5vcc: { tizentube: { GetVersion: () => version } },
        TceScript: { load() { loads++; } }
    };
    const remote = {
        dataset: { src: url + '?v=123.4' },
        removeAttribute(name) {
            assert.equal(name, 'data-src');
            delete this.dataset.src;
        }
    };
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

test('preview APKs start only their bundled JS before any Pages request', () => {
    const setup = source.slice(source.indexOf('// Install the TV script once'), source.indexOf('->RunScript(domWindow());'));
    assert.ok(setup.includes('html_names::kDataSrcAttr'));
    assert.ok(!setup.includes('html_names::kSrcAttr'));
    assert.match(source, /->RunScript\(domWindow\(\)\);[^}]+FastHasAttribute\(html_names::kDataSrcAttr\)[^}]+setAttribute\(html_names::kSrcAttr/);
    for (const version of ['1.0.0-dev.1', '12.34.56-dev.10']) {
        const { remote, requests, timers, loads, window } = page(version);
        assert.equal(remote.dataset.src, undefined);
        assert.equal(window.__tceFallback, true);
        assert.equal(loads(), 1);
        assert.equal(timers.size, 0);
        assert.deepEqual(requests, []);
    }
});

test('stable and development APKs keep the remote URL for Pages or local interception', () => {
    for (const version of ['1.0.0', '2.0.3', 'unknown', '1.0.0-dev.0']) {
        const { remote, loads, timers } = page(version);
        assert.equal(remote.dataset.src, url + '?v=123.4');
        assert.equal(loads(), 0);
        assert.ok(timers.has(8000));
    }
});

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
