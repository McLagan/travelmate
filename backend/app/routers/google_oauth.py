"""
Sign in with Google: /auth/providers, /auth/google/login, /auth/google/callback.

The browser is redirected back to "/" with the session in an httpOnly cookie and only the outcome in the #fragment
(google=ok or google_error=<code>); the page removes the fragment from the address bar at once.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.services import google_auth
from app.services.google_auth import GoogleAuthError
from app.utils import ratelimit as rl
from app.utils.auth import client_ip, set_session_cookie

router = APIRouter()

COOKIE = "tm_google_flow"
COOKIE_PATH = "/auth/google"


def _secure() -> bool:
    return settings.APP_BASE_URL.lower().startswith("https://")


def _back(fragment: str) -> RedirectResponse:
    r = RedirectResponse(f"/#{fragment}", status_code=303)
    r.headers["Cache-Control"] = "no-store"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.delete_cookie(COOKIE, path=COOKIE_PATH)
    return r


@router.get("/providers")
def providers():
    """Which sign-in buttons the page may show."""
    return {"google": google_auth.enabled()}


@router.get("/google/login")
def google_login(request: Request):
    if not google_auth.enabled():
        return _back("google_error=not_configured")
    try:
        rl.check_and_record(f"google:ip:{client_ip(request)}", 30, 600)
    except HTTPException:
        return _back("google_error=too_many")
    url, cookie = google_auth.start_flow()
    r = RedirectResponse(url, status_code=303)
    r.headers["Cache-Control"] = "no-store"
    # Lax: the cookie must come back on the top-level redirect from Google
    r.set_cookie(COOKIE, cookie, max_age=google_auth.FLOW_TTL_SECONDS, httponly=True, secure=_secure(),
                 samesite="lax", path=COOKIE_PATH)
    return r


@router.get("/google/callback")
def google_callback(request: Request, code: str = "", state: str = "", error: str = "",
                    db: Session = Depends(get_db)):
    if not google_auth.enabled():
        return _back("google_error=not_configured")
    try:
        rl.check_and_record(f"google:ip:{client_ip(request)}", 30, 600)
    except HTTPException:
        return _back("google_error=too_many")
    if error:                                                  # e.g. access_denied: the person pressed Cancel
        return _back("google_error=cancelled")
    if not code:
        return _back("google_error=failed")
    try:
        nonce, verifier = google_auth.read_flow(request.cookies.get(COOKIE), state)
        tokens = google_auth.exchange_code(code, verifier)
        claims = google_auth.verify_id_token(tokens["id_token"], tokens.get("access_token"), nonce)
        user = google_auth.sign_in_or_create(db, claims)
    except GoogleAuthError as e:
        return _back(f"google_error={e.code}")
    r = _back("google=ok")                              # no token in the address: the session is the httpOnly cookie
    set_session_cookie(r, user)
    return r
