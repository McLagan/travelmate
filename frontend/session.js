/* Browser session (front end). Loaded FIRST on every page.

   The server keeps the session in an httpOnly cookie, which JavaScript cannot read: a script injected into a page
   (XSS) can no longer steal the sign-in token, as it could when the token lived in localStorage. This file:

   1. makes every request to our own server carry the cookie and an "X-Requested-With" header. The server refuses
      requests that change data and rely on the cookie without that header: a page of another site cannot add it
      (that is the protection against cross-site request forgery);
   2. removes Authorization headers from those requests: the cookie is the only credential, and a leftover
      "Bearer null" must not override it;
   3. gives Session.flag(): is the person signed in? It reads "tm_signed_in", a harmless twin cookie that the
      server sets and clears together with the session (it is not a credential, it only says "a session exists"). */
(function () {
    'use strict';
    const SIGNED_IN = 'tm_signed_in';
    const nativeFetch = window.fetch.bind(window);

    function ours(url) {
        try { return new URL(url, location.href).origin === location.origin; } catch (e) { return false; }
    }

    window.fetch = function (input, init) {
        const url = typeof input === 'string' ? input : ((input && input.url) || String(input));
        if (!ours(url)) return nativeFetch(input, init);          // other sites get nothing from us
        const headers = new Headers((init && init.headers) || (input instanceof Request ? input.headers : undefined));
        headers.delete('Authorization');
        headers.set('X-Requested-With', 'XMLHttpRequest');
        const options = Object.assign({}, init, { headers: headers, credentials: 'same-origin' });
        return input instanceof Request ? nativeFetch(new Request(input, options)) : nativeFetch(input, options);
    };

    const Session = {
        /** '1' when a session exists, otherwise null (the old code tested localStorage 'token' the same way). */
        flag() {
            return document.cookie.split(';').some(c => c.trim() === SIGNED_IN + '=1') ? '1' : null;
        },
        /** Forget the session in this page at once (the server removes the real cookie in logout()). */
        clearFlag() {
            document.cookie = SIGNED_IN + '=; Max-Age=0; path=/; SameSite=Lax' + (location.protocol === 'https:' ? '; Secure' : '');
        },
        /** Sign out: the page forgets the session immediately; the server removes the httpOnly cookie. */
        async logout() {
            Session.clearFlag();
            try { await fetch('/auth/logout', { method: 'POST', keepalive: true }); }
            catch (e) { /* offline: the cookie ends by itself */ }
        },
    };
    window.Session = Session;

    // The previous version kept the sign-in token itself in localStorage, readable by any script: remove it.
    try { localStorage.removeItem('token'); } catch (e) { /* storage blocked */ }
})();
