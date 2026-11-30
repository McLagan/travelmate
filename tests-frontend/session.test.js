// Tests of frontend/session.js: the cookie session in the browser. Run: npm ci && npm test (in this folder).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');

const SESSION_JS = fs.readFileSync(path.join(__dirname, '..', 'frontend', 'session.js'), 'utf8');

/** A page on https://mandry.live with a recording "network"; session.js is loaded into it. */
function page({ cookie, legacyToken } = {}) {
    const dom = new JSDOM('<!doctype html><body></body>', { url: 'https://mandry.live/trips', runScripts: 'outside-only' });
    const w = dom.window;
    w.Headers = Headers; w.Request = Request;                        // jsdom has no fetch API of its own
    const calls = [];
    w.fetch = async (input, init) => { calls.push({ input, init }); return { ok: true, status: 200 }; };
    if (cookie) w.document.cookie = cookie;
    if (legacyToken) w.localStorage.setItem('token', legacyToken);
    w.eval(SESSION_JS);
    return { w, calls, headersOf: c => new Headers(c.init.headers) };
}

test('requests to our server carry the cookie and the X-Requested-With header', async () => {
    const { w, calls, headersOf } = page();
    await w.fetch('/routes/', { method: 'POST', body: '{}' });
    assert.equal(calls.length, 1);
    assert.equal(headersOf(calls[0]).get('X-Requested-With'), 'XMLHttpRequest');
    assert.equal(calls[0].init.credentials, 'same-origin');
    assert.equal(calls[0].init.method, 'POST');
    assert.equal(calls[0].init.body, '{}');
});

test('absolute URLs of our own origin count as ours', async () => {
    const { w, calls, headersOf } = page();
    await w.fetch('https://mandry.live/auth/me');
    assert.equal(headersOf(calls[0]).get('X-Requested-With'), 'XMLHttpRequest');
});

test('other sites get no header, no cookie and no change', async () => {
    const { w, calls } = page();
    const init = { headers: { Accept: 'text/html' } };
    await w.fetch('https://nominatim.openstreetmap.org/search?q=x', init);
    assert.equal(calls[0].init, init);                                   // passed through untouched
    assert.equal(calls[0].init.credentials, undefined);
});

test('a lookalike address is another site', async () => {
    const { w, calls } = page();
    await w.fetch('https://mandry.live.evil.example/steal', {});
    assert.equal(calls[0].init.headers, undefined);
});

test('Authorization headers are removed, other headers stay', async () => {
    const { w, calls, headersOf } = page();
    await w.fetch('/routes/', { headers: { 'Content-Type': 'application/json', Authorization: 'Bearer null' } });
    const h = headersOf(calls[0]);
    assert.equal(h.get('Authorization'), null);
    assert.equal(h.get('Content-Type'), 'application/json');
});

test('headers given as Headers, as an array or as nothing all work', async () => {
    const { w, calls, headersOf } = page();
    await w.fetch('/a', { headers: new Headers({ Authorization: 'Bearer x', 'X-A': '1' }) });
    await w.fetch('/b', { headers: [['Authorization', 'Bearer x'], ['X-B', '2']] });
    await w.fetch('/c');
    assert.equal(headersOf(calls[0]).get('Authorization'), null);
    assert.equal(headersOf(calls[0]).get('X-A'), '1');
    assert.equal(headersOf(calls[1]).get('Authorization'), null);
    assert.equal(headersOf(calls[1]).get('X-B'), '2');
    assert.equal(headersOf(calls[2]).get('X-Requested-With'), 'XMLHttpRequest');
});

test('a Request object is handled too', async () => {
    const { w, calls } = page();
    await w.fetch(new Request('https://mandry.live/routes/', { method: 'DELETE', headers: { Authorization: 'Bearer x' } }));
    const sent = calls[0].input;
    assert.ok(sent instanceof Request);
    assert.equal(sent.method, 'DELETE');
    assert.equal(sent.headers.get('X-Requested-With'), 'XMLHttpRequest');
    assert.equal(sent.headers.get('Authorization'), null);
});

test('Session.flag() reads the readable twin cookie, nothing else', () => {
    assert.equal(page().w.Session.flag(), null);
    assert.equal(page({ cookie: 'tm_signed_in=1; path=/' }).w.Session.flag(), '1');
    assert.equal(page({ cookie: 'tm_signed_in=0; path=/' }).w.Session.flag(), null);
    assert.equal(page({ cookie: 'other_tm_signed_in=1; path=/' }).w.Session.flag(), null);
    assert.equal(page({ cookie: 'x=tm_signed_in=1; path=/' }).w.Session.flag(), null);
});

test('clearFlag() forgets the session in this page at once', () => {
    const { w } = page({ cookie: 'tm_signed_in=1; path=/' });
    assert.equal(w.Session.flag(), '1');
    w.Session.clearFlag();
    assert.equal(w.Session.flag(), null);
});

test('logout() clears the flag first, then asks the server to remove the httpOnly cookie', async () => {
    const { w, calls, headersOf } = page({ cookie: 'tm_signed_in=1; path=/' });
    const done = w.Session.logout();
    assert.equal(w.Session.flag(), null);                                // immediately, before the server answers
    await done;
    assert.equal(calls.length, 1);
    assert.equal(calls[0].input, '/auth/logout');
    assert.equal(calls[0].init.method, 'POST');
    assert.equal(calls[0].init.keepalive, true);                         // survives a page change right after
    assert.equal(headersOf(calls[0]).get('X-Requested-With'), 'XMLHttpRequest');
});

test('logout() works offline', async () => {
    const { w } = page({ cookie: 'tm_signed_in=1; path=/' });
    w.fetch = async () => { throw new TypeError('network down'); };
    await w.Session.logout();
    assert.equal(w.Session.flag(), null);
});

test('a token left in localStorage by the old version is removed', () => {
    const { w } = page({ legacyToken: 'eyJhbGciOi.old.token' });
    assert.equal(w.localStorage.getItem('token'), null);
});

test('other localStorage entries are not touched', () => {
    const dom = new JSDOM('<!doctype html>', { url: 'https://mandry.live/', runScripts: 'outside-only' });
    dom.window.Headers = Headers; dom.window.Request = Request; dom.window.fetch = async () => ({});
    dom.window.localStorage.setItem('travelmate_place_lang', 'sr');
    dom.window.eval(SESSION_JS);
    assert.equal(dom.window.localStorage.getItem('travelmate_place_lang'), 'sr');
});

test('the account page shows no password form to an account that has no password', async () => {
    const ACCOUNT_JS = fs.readFileSync(path.join(__dirname, '..', 'frontend', 'account.js'), 'utf8');
    for (const [hasPassword, expectForm] of [[false, false], [true, true]]) {
        const dom = new JSDOM('<!doctype html><div id="securityBox"></div>', { url: 'https://mandry.live/profile', runScripts: 'outside-only' });
        const w = dom.window;
        w.Headers = Headers; w.Request = Request;
        w.fetch = async () => ({ ok: true, status: 200, json: async () => ({ email: 'a@b.co', email_verified: true, has_password: hasPassword }) });
        w.document.cookie = 'tm_signed_in=1; path=/';
        w.eval(SESSION_JS);
        w.eval(ACCOUNT_JS);
        const box = w.document.getElementById('securityBox');
        await w.AccountSecurity.mount(box);
        assert.equal(!!box.querySelector('[data-form=pw]'), expectForm, `has_password=${hasPassword}`);
        assert.ok(box.querySelector('[data-act=logoutAll]'));
        if (!hasPassword) assert.match(box.textContent, /Forgot password/);
    }
});
