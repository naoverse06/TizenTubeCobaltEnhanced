// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import { setImmediate } from 'node:timers/promises';
import { createContext, Script } from 'node:vm';

// Run the same loader JS that GRIT packages for Blink.
const core = new URL('../../third_party/blink/renderer/core/', import.meta.url);
const source = await readFile(new URL('tce/tce_script_loader.cc', core), 'utf8');
const loader = await readFile(new URL('tce/script_loader.js', core), 'utf8');
const script = new Script(loader);
const header = await readFile(new URL('tce_script.h', core), 'utf8');
const url = header.match(/kTceScriptUrl\[\]\s*=\s*"([^"]+)"/)?.[1];
assert.equal(url, 'https://naoverse06.github.io/TizenTubeEnhanced/v1/userScript.js');

const shellRoot = new URL('../../cobalt/shell/', import.meta.url);
const startupScript = new Script(await readFile(new URL('embedded_resources/tce/startup.js', shellRoot), 'utf8'));

test('the TV startup script is embedded separately and registered only for YouTube', async () => {
    const build = await readFile(new URL('BUILD.gn', shellRoot), 'utf8');
    assert.match(build, /":embed_tce_startup"/);
    assert.match(build, /action\("embed_tce_startup"\)[^}]*"embedded_resources\/tce\/startup\.js"/);
    const shell = await readFile(new URL('browser/shell.cc', shellRoot), 'utf8');
    assert.match(shell, /AddDocumentStartJavaScript\(\s*base::UTF8ToUTF16\(base::as_string_view\(TceStartup::startup_js\)\),\s*\{"https:\/\/www\.youtube\.com"\}\)/);
});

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
    assert.equal(start('{"enableAdBlock":false}'), saved);
    assert.equal(start(null, saved, '/tv/'), saved);
    assert.equal(start('{"enableWhoIsWatchingMenu":true}'), saved);

    // After sign-in the guest visit can be old and the account selector still unseen.
    const firstVisit = { data: { data: {
        whos_watching_fullscreen_zero_accounts: { timesFired: 1, lastFired: old },
        'identity-changed': { timesFired: 1, lastFired: old }
    } } };
    const before = JSON.stringify(firstVisit);
    assert.equal(start(null, before), before);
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

test('repeated startup skips keep the real visit for restoring the default profile selection', () => {
    const visits = 'yt.leanback.default::recurring_actions';
    const backup = 'tce-profile-overrides';
    const selector = 'startup-screen-account-selector-with-guest';
    const record = time => JSON.stringify({ data: { data: { [selector]: { timesFired: 2, lastFired: time } } } });
    const storage = new Map([['ytaf-configuration', '{"enableWhoIsWatchingMenu":false}'], [visits, record(10)]]);
    const localStorage = { getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value) };
    function start(now) {
        const window = {};
        window.top = window;
        startupScript.runInNewContext({ window, location: { pathname: '/tv' }, localStorage, Date: { now: () => now } });
        return JSON.parse(storage.get(backup))[selector];
    }
    assert.deepEqual(start(20), { original: 10, created: false, applied: 20 });
    assert.deepEqual(start(30), { original: 10, created: false, applied: 30 });
    storage.set(visits, record(40));
    assert.deepEqual(start(50), { original: 40, created: false, applied: 50 });
    storage.set(visits, '{"data":{"data":{}}}');
    assert.deepEqual(start(60), { created: true, applied: 60 });
    assert.deepEqual(start(70), { created: true, applied: 70 });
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
    const shelf = (items, selectedIndex) => ({ shelfRenderer: { content: { horizontalListRenderer: { items, selectedIndex } } } });
    const home = (contents, selectedIndex) => JSON.stringify({ contents: { tvBrowseRenderer: { content: {
        tvSurfaceContentRenderer: { content: { sectionListRenderer: { contents, selectedIndex } } }
    } } } });
    const input = home([ad, shelf([video, ad, ad]), ad]);
    for (const settings of [null, '{"enableWhoIsWatchingMenu":true,"reloadHomeOnStartup":false}']) {
        const { window, json, original } = start(settings);
        assert.equal(JSON.stringify(json.parse(input)), home([shelf([video])]));
        const other = { tileRenderer: { contentId: 'other' } };
        const selected = home([ad, shelf([ad, video, other], 1), shelf([other])], 1);
        assert.equal(JSON.stringify(json.parse(selected)), home([shelf([video, other], 0), shelf([other])], 0));
        const more = (items, selectedIndex) => JSON.stringify({ continuationContents: {
            horizontalListContinuation: { items, selectedIndex }
        } });
        assert.equal(JSON.stringify(json.parse(more([ad, ad, video]))), more([video]));
        const nextPage = { continuationItemRenderer: {} };
        assert.equal(JSON.stringify(json.parse(more([video, ad, other, nextPage], 2))), more([video, other, nextPage], 1));
        assert.equal(JSON.stringify(json.parse(more([video, ad, nextPage], 1))), more([video, nextPage], 0));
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

test('Blink registers the loader before detaching the parser and activates Pages only after selection', async () => {
    const document = await readFile(new URL('dom/document.cc', core), 'utf8');
    const resources = await readFile(new URL('../../public/blink_resources.grd', core), 'utf8');
    const sources = await readFile(new URL('tce/build.gni', core), 'utf8');
    assert.match(document, /void Document::ImplicitClose\(\)[^}]*InstallTceScript\(\*this\);[^}]*DetachParser\(\)/);
    assert.match(sources, /"tce_script_loader\.cc"/);
    assert.match(resources, /name="IDR_TCE_SCRIPT_LOADER_JS" file="\.\.\/renderer\/core\/tce\/script_loader\.js"/);
    assert.ok(source.includes('UncompressResourceAsASCIIString(IDR_TCE_SCRIPT_LOADER_JS)'));
    assert.doesNotMatch(loader, /[^\x00-\x7f]/);

    const tvPage = source.indexOf('IsTceTvPage(');
    const runLoader = source.indexOf('->RunScript(document.domWindow())');
    assert.notEqual(tvPage, -1, 'Expected the TV page check before the loader');
    assert.notEqual(runLoader, -1, 'Expected Blink to run the TCE loader');

    const setup = source.slice(tvPage, runLoader);
    assert.match(source.slice(0, tvPage), /IsA<HTMLDocument>\(document\)[\s\S]*IsMainFrame\(\)/);
    assert.match(setup, /document\.getElementById\(script_id\)/);
    assert.match(setup, /setAttribute\(html_names::kDataSrcAttr/);
    assert.doesNotMatch(setup, /html_names::kSrcAttr/);

    // Preview builds remove data-src while the loader runs.
    const activation = source.slice(runLoader, source.indexOf('}', runLoader));
    assert.match(activation, /FastHasAttribute\(html_names::kDataSrcAttr\)[\s\S]*setAttribute\(html_names::kSrcAttr/);
});

test('preview and Alpha APKs start only their bundled JS before any Pages request', () => {
    for (const version of ['1.0.0-dev.1', '12.34.56-dev.10', '0.0.0-alpha.1']) {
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
