"""
Sign in with Google: OpenID Connect, authorization code flow with PKCE.

- The browser is sent to Google; Google comes back to /auth/google/callback with a one-time `code`.
- The server swaps the code for an ID token (server-to-server, with the client secret), checks the token's
  signature (Google's public keys), audience, issuer, expiry, nonce and `email_verified`, and only then
  signs the person in with our own session token.
- `state`, `nonce` and the PKCE verifier live in a short-lived signed httpOnly cookie, not on the server.
- Nothing from Google (code, tokens, email) is written to the logs.
"""

import base64
import hashlib
import json
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple
from urllib.parse import urlencode

import httpx
import jwt
from jwt import PyJWTError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models.user import User, UserIdentity
from app.utils.auth import find_user_by_email, normalize_email

PROVIDER = "google"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
FLOW_TTL_SECONDS = 600
_FLOW_AUD = "tm-google-flow"          # a flow cookie can never be used as a session token (and vice versa)

_jwks = {"keys": None, "at": 0.0}
_jwks_lock = threading.Lock()


class GoogleAuthError(Exception):
    """`code` is a short word the front end turns into a message; the details are never shown to the person."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def enabled() -> bool:
    return bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET)


# ---------- the start of the flow ----------

def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def start_flow() -> Tuple[str, str]:
    """(url to send the browser to, value of the flow cookie)."""
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)                       # 64 chars, within the 43..128 PKCE range
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    url = AUTH_URL + "?" + urlencode({
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": settings.GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    })
    cookie = jwt.encode(
        {"aud": _FLOW_AUD, "st": state, "no": nonce, "cv": verifier,
         "exp": datetime.now(timezone.utc) + timedelta(seconds=FLOW_TTL_SECONDS)},
        settings.SECRET_KEY, algorithm="HS256")
    return url, cookie


def read_flow(cookie: Optional[str], state: Optional[str]) -> Tuple[str, str]:
    """(nonce, PKCE verifier) from the flow cookie when `state` from Google matches it."""
    if not cookie or not state:
        raise GoogleAuthError("expired")
    try:
        # "require": a token without audience or expiry is refused, not silently accepted
        data = jwt.decode(cookie, settings.SECRET_KEY, algorithms=["HS256"], audience=_FLOW_AUD,
                          options={"require": ["aud", "exp"]})
    except PyJWTError:
        raise GoogleAuthError("expired")
    if data.get("aud") != _FLOW_AUD or not all(isinstance(data.get(k), str) for k in ("st", "no", "cv")):
        raise GoogleAuthError("expired")
    if not secrets.compare_digest(data["st"], state):
        raise GoogleAuthError("failed")
    return data["no"], data["cv"]


# ---------- Google's side ----------

def exchange_code(code: str, verifier: str) -> dict:
    try:
        r = httpx.post(TOKEN_URL, data={
            "code": code,
            "client_id": settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
            "redirect_uri": settings.GOOGLE_REDIRECT_URI,
            "grant_type": "authorization_code",
            "code_verifier": verifier,
        }, timeout=10)
    except httpx.HTTPError:
        raise GoogleAuthError("failed")
    if r.status_code != 200:
        raise GoogleAuthError("failed")
    try:
        data = r.json()
    except ValueError:
        raise GoogleAuthError("failed")
    if not data.get("id_token"):
        raise GoogleAuthError("failed")
    return data


def _fetch_jwks() -> dict:
    try:
        r = httpx.get(JWKS_URL, timeout=10)
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError):
        raise GoogleAuthError("failed")


def _keys_for(kid: Optional[str]) -> dict:
    """Google's public keys, cached for an hour; fetched again once when the token names an unknown key."""
    with _jwks_lock:
        fresh = _jwks["keys"] is not None and time.time() - _jwks["at"] < 3600
        if fresh and any(k.get("kid") == kid for k in _jwks["keys"].get("keys", [])):
            return _jwks["keys"]
        _jwks["keys"] = _fetch_jwks()
        _jwks["at"] = time.time()
        return _jwks["keys"]


def _public_key(kid: Optional[str]):
    """Google's public key of that id as a key object (None when Google publishes no such key)."""
    for k in _keys_for(kid).get("keys", []):
        if kid and k.get("kid") == kid and k.get("kty") == "RSA":
            return jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(k))
    return None


def verify_id_token(id_token: str, access_token: Optional[str], nonce: str) -> dict:
    """Claims of a valid Google ID token for this app; GoogleAuthError otherwise."""
    try:
        header = jwt.get_unverified_header(id_token)
        if header.get("alg") != "RS256":
            raise GoogleAuthError("failed")
        key = _public_key(header.get("kid"))
        if key is None:
            raise GoogleAuthError("failed")
        claims = jwt.decode(id_token, key, algorithms=["RS256"], audience=settings.GOOGLE_CLIENT_ID,
                            issuer=list(ISSUERS), leeway=10,
                            options={"require": ["aud", "exp", "iss", "sub"]})
    except (PyJWTError, ValueError, KeyError):
        raise GoogleAuthError("failed")
    at_hash = claims.get("at_hash")
    if at_hash is not None:
        # the hash of the access token that came with the ID token (left half of its SHA-256)
        expected = _b64url(hashlib.sha256((access_token or "").encode("ascii", "ignore")).digest()[:16])
        if not access_token or not secrets.compare_digest(str(at_hash), expected):
            raise GoogleAuthError("failed")
    if not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
        raise GoogleAuthError("failed")
    if not claims.get("sub") or not claims.get("email"):
        raise GoogleAuthError("failed")
    if claims.get("email_verified") not in (True, "true"):
        raise GoogleAuthError("unverified_email")        # never trust an address Google has not confirmed
    return claims


# ---------- our side: who is this ----------

def _display_name(claims: dict, email: str) -> str:
    name = " ".join(str(claims.get("name") or "").split())[:100]
    return name if len(name) >= 2 else email.split("@")[0][:100]


def sign_in_or_create(db: Session, claims: dict) -> User:
    """
    1. This Google account is already linked  -> that user.
    2. An account with the same (Google-confirmed) email exists -> link Google to it.
       If that account's email was never confirmed, its password and sessions are cleared first: otherwise
       someone who registered with the owner's address in advance would keep access to the account.
    3. Otherwise a new account without a password (the person can set one later with "Forgot password").
    """
    sub = str(claims["sub"])
    email = normalize_email(claims["email"])

    ident = db.query(UserIdentity).filter(UserIdentity.provider == PROVIDER, UserIdentity.subject == sub).first()
    if ident:
        user = db.query(User).filter(User.id == ident.user_id).first()
        if not user or not user.is_active:
            raise GoogleAuthError("blocked")
        return user

    user = find_user_by_email(db, email)
    if user:
        if not user.is_active:
            raise GoogleAuthError("blocked")
        if not user.email_verified:
            user.password_hash = None
            user.token_version = (user.token_version or 0) + 1
        user.email_verified = True
    else:
        user = User(name=_display_name(claims, email), email=email, password_hash=None, email_verified=True)
        db.add(user)
        db.flush()
    db.add(UserIdentity(user_id=user.id, provider=PROVIDER, subject=sub, email=email))
    try:
        db.commit()
    except IntegrityError:                                   # two sign-ins at once: the other one won
        db.rollback()
        ident = db.query(UserIdentity).filter(UserIdentity.provider == PROVIDER,
                                              UserIdentity.subject == sub).first()
        user = db.query(User).filter(User.id == ident.user_id).first() if ident else None
        if not user or not user.is_active:
            raise GoogleAuthError("failed")
        return user
    db.refresh(user)
    return user
