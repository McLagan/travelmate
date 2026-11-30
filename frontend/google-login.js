/* Sign in with Google (front end).
   - Loaded BEFORE app.js: the first lines take the session token that /auth/google/callback leaves in the
     #fragment and put it where app.js looks for it, so the app starts already signed in.
   - After the page is ready: asks /auth/providers and, only when Google is configured on the server,
     adds a "Continue with Google" button to the sign-in / sign-up window. */
(function () {
    const MESSAGES = {
        cancelled: 'Google sign-in was cancelled.',
        failed: 'Google sign-in did not work. Please try again.',
        expired: 'The Google sign-in took too long. Please try again.',
        unverified_email: 'Google has not confirmed this email address, so we cannot use it.',
        blocked: 'This account is disabled.',
        too_many: 'Too many attempts. Please wait a few minutes.',
        not_configured: 'Sign-in with Google is not set up yet.',
    };

    // ---- result of the redirect: #google=<session token> or #google_error=<code> ----
    let errorCode = null;
    try {
        const params = new URLSearchParams(location.hash.slice(1));
        const token = params.get('google');
        const err = params.get('google_error');
        if (token || err) {
            history.replaceState(null, '', location.pathname + location.search);   // the token must not stay in the address bar / history
        }
        if (token && /^[A-Za-z0-9._-]{20,2000}$/.test(token)) {
            localStorage.setItem('token', token);
        } else if (err) {
            errorCode = Object.prototype.hasOwnProperty.call(MESSAGES, err) ? err : 'failed';
        }
    } catch (e) { /* storage blocked: the person simply stays signed out */ }

    const G_LOGO = '<svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">'
        + '<path fill="#4285F4" d="M17.64 9.2c0-.637-.057-1.251-.164-1.84H9v3.481h4.844a4.14 4.14 0 0 1-1.796 2.716v2.259h2.908c1.702-1.567 2.684-3.875 2.684-6.615z"/>'
        + '<path fill="#34A853" d="M9 18c2.43 0 4.467-.806 5.956-2.18l-2.908-2.259c-.806.54-1.837.86-3.048.86-2.344 0-4.328-1.584-5.036-3.711H.957v2.332A8.997 8.997 0 0 0 9 18z"/>'
        + '<path fill="#FBBC05" d="M3.964 10.71A5.41 5.41 0 0 1 3.682 9c0-.593.102-1.17.282-1.71V4.958H.957A8.996 8.996 0 0 0 0 9c0 1.452.348 2.827.957 4.042l3.007-2.332z"/>'
        + '<path fill="#EA4335" d="M9 3.58c1.321 0 2.508.454 3.44 1.345l2.582-2.58C13.463.891 11.426 0 9 0A8.997 8.997 0 0 0 .957 4.958L3.964 7.29C4.672 5.163 6.656 3.58 9 3.58z"/>'
        + '</svg>';

    const CSS = `
    .google-auth { display: flex; flex-direction: column; gap: .75rem; margin-top: 1rem; }
    .google-auth-sep { display: flex; align-items: center; gap: .75rem; color: #6b7280; font-size: .85rem; }
    .google-auth-sep::before, .google-auth-sep::after { content: ""; flex: 1; height: 1px; background: #d1d5db; }
    .google-auth-btn { display: flex; align-items: center; justify-content: center; gap: .6rem; width: 100%;
        box-sizing: border-box; padding: .6rem 1rem; border: 1px solid #dadce0; border-radius: 8px; background: #fff;
        color: #3c4043; font-family: inherit; font-weight: 500; font-size: .95rem; line-height: 1.2;
        text-decoration: none; cursor: pointer; }
    .google-auth-btn:hover { background: #f8f9fa; box-shadow: 0 1px 2px rgba(60,64,67,.3); }
    `;

    function addButton() {
        const modalBody = document.querySelector('#authModal .modal-body');
        if (!modalBody || modalBody.querySelector('.google-auth')) return;
        const style = document.createElement('style');
        style.textContent = CSS;
        document.head.appendChild(style);

        const box = document.createElement('div');
        box.className = 'google-auth';
        box.innerHTML = '<div class="google-auth-sep">or</div>'
            + '<a class="google-auth-btn" href="/auth/google/login">' + G_LOGO + '<span>Continue with Google</span></a>';
        const toggle = modalBody.querySelector('.auth-toggle');
        modalBody.insertBefore(box, toggle || null);

        // not on the "forgot password" screen
        const forgot = document.getElementById('forgotForm');
        if (forgot && window.MutationObserver) {
            const sync = () => { box.style.display = forgot.style.display === 'none' ? '' : 'none'; };
            new MutationObserver(sync).observe(forgot, { attributes: true, attributeFilter: ['style'] });
            sync();
        }
    }

    function showError() {
        if (!errorCode) return;
        const text = MESSAGES[errorCode];
        if (window.app && typeof window.app.showStatus === 'function') window.app.showStatus(text, 'error');
        else window.alert(text);
    }

    async function init() {
        try {
            const r = await fetch('/auth/providers', { headers: { Accept: 'application/json' } });
            if (r.ok && (await r.json()).google) addButton();
        } catch (e) { /* no button: password sign-in still works */ }
        if (errorCode) setTimeout(showError, 600);     // app.js creates window.app on load
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
