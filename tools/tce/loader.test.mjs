// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import { setImmediate } from 'node:timers/promises';
import { createContext, Script } from 'node:vm';

// Exercise Blink's actual inline JavaScript without compiling the browser.
const core = new URL('../../third_party/blink/renderer/core/', import.meta.url);
const source = await readFile(new URL('dom/document.cc', core), 'utf8');
const loader = [...source.matchAll(/R"JS\(([\s\S]*?)\)JS"/g)].find(m => m[1].includes('tce-userscript'));
assert.ok(loader, 'Expected the TCE loader in Document::ImplicitClose');
const script = new Script(loader[1]);
const header = await readFile(new URL('tce_script.h', core), 'utf8');
const url = header.match(/kTceScriptUrl\[\]\s*=\s*"([^"]+)"/)?.[1];
assert.equal(url, 'https://naoverse06.github.io/TizenTubeEnhanced/v1/userScript.js');

const shell = await readFile(new URL('../../cobalt/shell/browser/shell.cc', import.meta.url), 'utf8');
const startup = shell.match(/AddDocumentStartJavaScript\(\s*uR"JS\(([\s\S]*?)\)JS",\s*\{"https:\/\/www\.youtube\.com"\}/);
assert.ok(startup, 'Expected a document-start script restricted to YouTube');
const startupScript = new Script(startup[1]);

test('the TV startup script applies the selector setting before YouTube caches past visits', () => {
    const storageKey = 'yt.leanback.default::recurring_actions';
    const selector = 'startup-screen-account-selector-with-guest';
    const now = Date.UTC(2026, 0, 20);
    const old = now - 13 * 60 * 60 * 1000;
    const saved = JSON.stringify({ data: { data: {
        [selector]: { timesFired: 3, lastFired: old }, other: { lastFired: old }
    } } });
    function start(settings, record = saved, pathname = '/tv', subframe = false) {
        const window = {};
        window.top = subframe ? {} : window;
        const storage = new Map([['ytaf-configuration', settings], [storageKey, record]]);
        const localStorage = { getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value) };
        startupScript.runInNewContext({ window, location: { pathname }, localStorage, Date: { now: () => now } });
        return storage.get(storageKey);
    }

    const disabled = '{"enableWhoIsWatchingMenu":false,"permanentlyEnableWhoIsWatchingMenu":true}';
    const expected = JSON.parse(saved);
    expected.data.data[selector].lastFired = now;
    assert.deepEqual(JSON.parse(start(disabled)), expected);
    assert.deepEqual(JSON.parse(start('{"enableAdBlock":false}')), expected);
    assert.deepEqual(JSON.parse(start(null, saved, '/tv/')), expected);
    assert.equal(start('{"enableWhoIsWatchingMenu":true}'), saved);

    // After sign-in the guest visit can be old and the account selector still unseen.
    const firstVisit = { data: { data: {
        whos_watching_fullscreen_zero_accounts: { timesFired: 1, lastFired: old },
        'identity-changed': { timesFired: 1, lastFired: old }
    } } };
    const before = JSON.stringify(firstVisit);
    assert.equal(start('{"enableWhoIsWatchingMenu":true}', before), before);
    firstVisit.data.data[selector] = { timesFired: 0, dailiesBitSet: 0, lastFired: now };
    assert.deepEqual(JSON.parse(start('{"enableWhoIsWatchingMenu":false}', before)), firstVisit);

    assert.equal(start(disabled, saved, '/watch'), saved);
    assert.equal(start(disabled, saved, '/tv', true), saved);
    assert.equal(start(disabled, null), null);
    assert.equal(start(disabled, '{}'), '{}');
    assert.equal(start(disabled, 'broken'), 'broken');
    assert.equal(start('broken'), saved);
});

test('the first Home response is filtered before the userscript takes over', () => {
    function start(settings, pathname = '/tv') {
        const window = {};
        window.top = window;
        const localStorage = { getItem: key => key === 'ytaf-configuration' ? settings : null };
        const context = createContext({ window, location: { pathname }, localStorage });
        const json = new Script('JSON').runInContext(context);
        const original = json.parse;
        startupScript.runInContext(context);
        return { window, json, original };
    }

    const ad = { adSlotRenderer: {} };
    const video = { tileRenderer: { contentId: 'regular' } };
    const shelf = items => ({ shelfRenderer: { content: { horizontalListRenderer: { items } } } });
    const home = contents => JSON.stringify({ contents: { tvBrowseRenderer: { content: {
        tvSurfaceContentRenderer: { content: { sectionListRenderer: { contents } } }
    } } } });
    const input = home([ad, shelf([video, ad, ad]), ad]);
    for (const settings of [null, '{"enableWhoIsWatchingMenu":true,"reloadHomeOnStartup":false}']) {
        const { window, json, original } = start(settings);
        assert.equal(JSON.stringify(json.parse(input)), home([shelf([video])]));
        const more = items => JSON.stringify({ continuationContents: { horizontalListContinuation: { items } } });
        assert.equal(JSON.stringify(json.parse(more([ad, ad, video]))), more([video]));
        assert.equal(json.parse('{"n":1}', (key, value) => key === 'n' ? 2 : value).n, 2);
        window.__tceStarted = true;
        assert.equal(JSON.stringify(json.parse(input)), input);
        assert.equal(json.parse, original);
    }
    for (const { json, original } of [start('{"enableAdBlock":false}'), start(null, '/watch')]) {
        assert.equal(json.parse, original);
    }

    // The userscript can wrap the startup parser before it signals that it has started.
    const { window, json } = start(null);
    const startupParse = json.parse;
    const userscriptParse = text => startupParse(text);
    json.parse = userscriptParse;
    window.__tceStarted = true;
    assert.equal(JSON.stringify(json.parse(input)), input);
    assert.equal(json.parse, userscriptParse);
});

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

test('Blink waits for the loader to choose Pages before setting the script src', () => {
    const tvPage = source.lastIndexOf('IsTceTvPage(', loader.index);
    const runLoader = source.indexOf('->RunScript(domWindow())', loader.index);
    assert.notEqual(tvPage, -1, 'Expected the TV page check before the loader');
    assert.notEqual(runLoader, -1, 'Expected Blink to run the TCE loader');

    const setup = source.slice(tvPage, runLoader);
    assert.match(setup, /setAttribute\(html_names::kDataSrcAttr/);
    assert.doesNotMatch(setup, /html_names::kSrcAttr/);

    // Preview builds remove data-src while the loader runs.
    const activation = source.slice(runLoader, source.indexOf('}', runLoader));
    assert.match(activation, /FastHasAttribute\(html_names::kDataSrcAttr\)[\s\S]*setAttribute\(html_names::kSrcAttr/);
});

test('preview APKs start only their bundled JS before any Pages request', () => {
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
