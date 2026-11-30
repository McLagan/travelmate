// The "My Trips" page as a browser runs it: session.js + config.js + trips.js on trips.html, with the server faked.
// This catches what a syntax check cannot: a script that throws while the page loads (e.g. a helper that no longer exists).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM, ResourceLoader, VirtualConsole } = require('jsdom');

const FRONTEND = path.join(__dirname, '..', 'frontend');
const ORIGIN = 'https://mandry.live';

/** Serves our own scripts from ./frontend and nothing else (no CDN, no fonts, no network). */
class LocalLoader extends ResourceLoader {
    fetch(url) {
        if (!url.startsWith(ORIGIN + '/')) return null;
        const file = path.join(FRONTEND, url.slice(ORIGIN.length + 1).split('?')[0]);
        return fs.existsSync(file) ? Promise.resolve(fs.readFileSync(file)) : null;
    }
}

const ITALIA = {
    id: 5, name: 'Italia', start_date: '2027-06-14', my_role: 'owner', shared_count: 1,
    waypoints: [
        { name: 'Суботица, Сербия', stop_type: 'pass', leg_mode: 'road' },
        { name: 'Рим, Италия', stop_type: 'overnight', nights: 2, lodging_price: 100, lodging_currency: 'EUR', leg_mode: 'road' },
        { name: 'Суботица, Сербия', stop_type: 'pass', leg_mode: 'road' },
    ],
};

function reply(status, body) {
    const text = body === undefined ? '' : JSON.stringify(body);
    return { ok: status >= 200 && status < 300, status, text: async () => text, json: async () => body };
}

/** Opens /trips. `routes` is what the server answers for the trip list (a function or a value). */
async function openTrips({ signedIn = true, routes = () => reply(200, { routes: [ITALIA], total: 1 }) } = {}) {
    const errors = [];
    const requests = [];
    const virtualConsole = new VirtualConsole();
    virtualConsole.on('jsdomError', e => errors.push(String(e.detail || e.message || e)));
    const dom = await JSDOM.fromFile(path.join(FRONTEND, 'trips.html'), {
        url: ORIGIN + '/trips', runScripts: 'dangerously', resources: new LocalLoader(), virtualConsole, pretendToBeVisual: true,
        beforeParse(window) {
            window.Headers = Headers; window.Request = Request;
            if (signedIn) window.document.cookie = 'tm_signed_in=1; path=/';
            window.addEventListener('error', e => errors.push(`${e.error ? e.error.name + ': ' : ''}${e.message}`));
            window.fetch = async (input, init) => {
                const url = new URL(typeof input === 'string' ? input : input.url, ORIGIN);
                requests.push({ path: url.pathname + url.search, headers: new Headers((init || {}).headers), method: (init || {}).method || 'GET' });
                if (url.pathname === '/auth/me') return signedIn ? reply(200, { name: 'Evgenii Lagan' }) : reply(404, { detail: 'x' });
                if (url.pathname === '/sharing/invitations') return reply(200, []);
                if (url.pathname === '/routes/') return typeof routes === 'function' ? routes() : routes;
                return reply(404, { detail: 'not found' });
            };
        },
    });
    const box = dom.window.document.getElementById('tripsList');
    for (let i = 0; i < 100 && /Loading/.test(box.textContent); i++) await new Promise(r => setTimeout(r, 20));
    return { box, errors, requests, window: dom.window };
}

test('the trip list is drawn for a signed-in person', async () => {
    const { box, errors, requests, window } = await openTrips();
    assert.deepEqual(errors, [], 'the page threw while loading');
    assert.equal(window.document.getElementById('userName').textContent, 'Evgenii Lagan');
    assert.match(box.textContent, /Italia/);
    assert.match(box.textContent, /shared with 1/);
    assert.ok(box.querySelector('a[href="/trip?id=5"]'), 'Open link to the trip');
    const list = requests.find(r => r.path.startsWith('/routes/'));
    assert.ok(list, 'the page asked the server for the trips');
    assert.equal(list.headers.get('X-Requested-With'), 'XMLHttpRequest');
    assert.equal(list.headers.get('Authorization'), null);
});

test('invitations are asked for as well', async () => {
    const { requests, errors } = await openTrips();
    assert.deepEqual(errors, []);
    assert.ok(requests.some(r => r.path === '/sharing/invitations'));
});

test('a hint is shown, and no trips are asked for, when the person is not signed in', async () => {
    const { box, requests, errors } = await openTrips({ signedIn: false });
    assert.deepEqual(errors, []);
    assert.match(box.textContent, /Sign in on the/);
    assert.deepEqual(requests.filter(r => r.path !== '/auth/me'), [], 'no trips or invitations are asked for');
});

test('an empty list says so', async () => {
    const { box, errors } = await openTrips({ routes: () => reply(200, { routes: [], total: 0 }) });
    assert.deepEqual(errors, []);
    assert.match(box.textContent, /No trips yet/);
});

test('a server error is shown, not an endless "Loading"', async () => {
    const { box, errors } = await openTrips({ routes: () => reply(500, { detail: 'boom' }) });
    assert.deepEqual(errors, []);
    assert.match(box.textContent, /Could not load trips/);
});
