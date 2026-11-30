"""
Tests for "Sign in with Google". Google itself is replaced: the ID tokens are real RS256 JWTs signed with a key
generated here, and the key set / code exchange are patched in. Run from backend/:  python -m pytest test_google_auth.py
"""

import json
import os
import time
from urllib.parse import urlparse, parse_qs

os.environ.setdefault("SECRET_KEY", "test-secret-key-test-secret-key-0123456789")
os.environ.setdefault("DATABASE_URL", "sqlite:///./_test_google.db")

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient
import jwt
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (all tables)
from app.config import settings
from app.database import Base, get_db
from app.models.user import User, UserIdentity
from app.routers import auth as auth_router
from app.routers import google_oauth
from app.services import google_auth
from app.utils import ratelimit
from app.utils.auth import hash_password, token_for

CLIENT_ID = "test-client.apps.googleusercontent.com"
KID = "test-key-1"

_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PRIVATE_PEM = _key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()).decode()
_PUBLIC_JWK = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(_key.public_key()))
_PUBLIC_JWK.update({"kid": KID, "use": "sig", "alg": "RS256"})
JWKS = {"keys": [_PUBLIC_JWK]}


class _NoRedirects:
    """The redirect itself is what we check, so the test client must not follow it."""

    def __init__(self, client):
        self._c = client
        self.cookies = client.cookies

    def get(self, *a, **kw):
        return self._c.get(*a, follow_redirects=False, **kw)

    def post(self, *a, **kw):
        return self._c.post(*a, follow_redirects=False, **kw)


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    app = FastAPI()
    app.include_router(auth_router.router, prefix="/auth")
    app.include_router(google_oauth.router, prefix="/auth")

    def _db():
        db = Session()
        try:
            yield db
        finally:
            db.close()
    app.dependency_overrides[get_db] = _db

    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", CLIENT_ID)
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "secret")
    monkeypatch.setattr(settings, "GOOGLE_REDIRECT_URI", "https://mandry.live/auth/google/callback")
    monkeypatch.setattr(settings, "APP_BASE_URL", "https://mandry.live")
    monkeypatch.setattr(google_auth, "_fetch_jwks", lambda: JWKS)
    google_auth._jwks["keys"] = None
    ratelimit._hits.clear()

    client = _NoRedirects(TestClient(app, base_url="https://mandry.live"))
    return type("Env", (), {"client": client, "Session": Session, "monkeypatch": monkeypatch})


def _id_token(nonce, **over):
    claims = {"iss": "https://accounts.google.com", "aud": CLIENT_ID, "sub": "1234567890",
              "email": "Traveller@Gmail.com", "email_verified": True, "name": "Anna Traveller",
              "nonce": nonce, "iat": int(time.time()), "exp": int(time.time()) + 600}
    claims.update(over)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, _PRIVATE_PEM, algorithm="RS256", headers={"kid": KID})


def _sign_in(env, **over):
    """Runs login -> (fake Google) -> callback; returns the callback response."""
    r = env.client.get("/auth/google/login")
    assert r.status_code == 303
    q = parse_qs(urlparse(r.headers["location"]).query)
    state, nonce = q["state"][0], q["nonce"][0]
    raw = over.pop("raw_id_token", None)
    id_token = raw or _id_token(over.pop("nonce", nonce), **over)
    env.monkeypatch.setattr(google_auth, "exchange_code",
                            lambda code, verifier: {"id_token": id_token, "access_token": "at"})
    return env.client.get("/auth/google/callback", params={"code": "abc", "state": over.get("state", state)})


def _fragment(r):
    return urlparse(r.headers["location"]).fragment


# ---------- the start ----------

def test_providers_reflects_configuration(env):
    assert env.client.get("/auth/providers").json() == {"google": True}
    env.monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", None)
    assert env.client.get("/auth/providers").json() == {"google": False}


def test_login_redirects_to_google_with_state_nonce_and_pkce(env):
    r = env.client.get("/auth/google/login")
    assert r.status_code == 303
    u = urlparse(r.headers["location"])
    assert u.netloc == "accounts.google.com"
    q = parse_qs(u.query)
    assert q["client_id"] == [CLIENT_ID]
    assert q["redirect_uri"] == ["https://mandry.live/auth/google/callback"]
    assert q["response_type"] == ["code"] and q["scope"] == ["openid email profile"]
    assert q["code_challenge_method"] == ["S256"]
    assert len(q["state"][0]) >= 20 and len(q["nonce"][0]) >= 20
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie and "path=/auth/google" in cookie


def test_login_when_not_configured(env):
    env.monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", None)
    r = env.client.get("/auth/google/login")
    assert _fragment(r) == "google_error=not_configured"


# ---------- a successful sign-in ----------

def test_new_user_is_created_without_password_and_gets_a_working_session(env):
    r = _sign_in(env)
    assert _fragment(r) == "google=ok"                      # the address carries no token
    assert r.headers["cache-control"] == "no-store" and r.headers["referrer-policy"] == "no-referrer"
    cookies = [c.lower() for c in r.headers.get_list("set-cookie")]
    session = next(c for c in cookies if c.startswith("tm_session="))
    assert "httponly" in session and "secure" in session and "samesite=lax" in session
    assert any(c.startswith("tm_signed_in=1") for c in cookies)
    me = env.client.get("/auth/me")                         # the session cookie signs the browser in
    body = me.json()
    assert body["email"] == "traveller@gmail.com" and body["name"] == "Anna Traveller"
    assert body["email_verified"] is True and body["has_password"] is False
    with env.Session() as db:
        assert db.query(User).count() == 1 and db.query(UserIdentity).count() == 1


def test_second_sign_in_reuses_the_same_user(env):
    _sign_in(env)
    env.client.cookies.clear()
    r = _sign_in(env)
    assert _fragment(r) == "google=ok"
    with env.Session() as db:
        assert db.query(User).count() == 1 and db.query(UserIdentity).count() == 1


def test_existing_confirmed_account_gets_google_linked_and_keeps_its_password(env):
    with env.Session() as db:
        db.add(User(name="Anna", email="traveller@gmail.com", password_hash=hash_password("correct horse battery"),
                    email_verified=True))
        db.commit()
    r = _sign_in(env)
    assert _fragment(r) == "google=ok"
    with env.Session() as db:
        u = db.query(User).one()
        assert u.password_hash and u.token_version == 0
        assert db.query(UserIdentity).one().user_id == u.id


def test_unconfirmed_account_is_taken_back_from_whoever_registered_it(env):
    """Someone registered the owner's address in advance: after the owner signs in with Google that
    person's password and sessions must stop working."""
    with env.Session() as db:
        u = User(name="Not Anna", email="traveller@gmail.com", password_hash=hash_password("attacker password 1"),
                 email_verified=False)
        db.add(u)
        db.commit()
        old_token = token_for(u)
    r = _sign_in(env)
    assert _fragment(r) == "google=ok"
    with env.Session() as db:
        u = db.query(User).one()
        assert u.password_hash is None and u.token_version == 1 and u.email_verified is True
    assert env.client.get("/auth/me", headers={"Authorization": f"Bearer {old_token}"}).status_code == 401
    login = env.client.post("/auth/login", data={"username": "traveller@gmail.com", "password": "attacker password 1"})
    assert login.status_code == 401


def test_account_without_password_cannot_use_password_login_or_change_password(env):
    _sign_in(env)
    login = env.client.post("/auth/login", data={"username": "traveller@gmail.com", "password": "anything at all 1"})
    assert login.status_code == 401
    ch = env.client.post("/auth/change-password", headers={"X-Requested-With": "XMLHttpRequest"},
                         json={"current_password": "x", "new_password": "a brand new password 1"})
    assert ch.status_code == 400 and "Forgot password" in ch.json()["detail"]


# ---------- everything that must be refused ----------

def test_disabled_account_is_refused(env):
    _sign_in(env)
    with env.Session() as db:
        db.query(User).one().is_active = False
        db.commit()
    env.client.cookies.clear()
    assert _fragment(_sign_in(env)) == "google_error=blocked"


def test_unverified_google_email_is_refused(env):
    assert _fragment(_sign_in(env, email_verified=False)) == "google_error=unverified_email"
    with env.Session() as db:
        assert db.query(User).count() == 0


@pytest.mark.parametrize("over", [
    {"aud": "someone-elses-client"},
    {"iss": "https://evil.example.com"},
    {"nonce": "not-the-nonce"},
    {"exp": int(time.time()) - 10},
    {"sub": None},
    {"email": None},
    {"aud": None},          # python-jose alone would let a token without audience / expiry / issuer through
    {"exp": None},
    {"iss": None},
])
def test_bad_id_token_claims_are_refused(env, over):
    assert _fragment(_sign_in(env, **over)) == "google_error=failed"
    with env.Session() as db:
        assert db.query(User).count() == 0


def test_token_signed_with_another_key_is_refused(env):
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = other.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption()).decode()
    forged = jwt.encode({"iss": "https://accounts.google.com", "aud": CLIENT_ID, "sub": "1", "email": "a@b.co",
                         "email_verified": True, "nonce": "x", "exp": int(time.time()) + 600},
                        pem, algorithm="RS256", headers={"kid": KID})
    assert _fragment(_sign_in(env, raw_id_token=forged)) == "google_error=failed"


@pytest.mark.parametrize("key, alg", [(None, "none"), ("x" * 40, "HS256")])
def test_unsigned_or_wrongly_signed_token_is_refused(env, key, alg):
    forged = jwt.encode({"iss": "https://accounts.google.com", "aud": CLIENT_ID, "sub": "1", "email": "a@b.co",
                         "email_verified": True, "exp": int(time.time()) + 600}, key, algorithm=alg,
                        headers={"kid": KID})
    assert _fragment(_sign_in(env, raw_id_token=forged)) == "google_error=failed"


def test_state_mismatch_is_refused(env):
    r = env.client.get("/auth/google/login")
    assert r.status_code == 303
    env.monkeypatch.setattr(google_auth, "exchange_code", lambda c, v: pytest.fail("must not exchange the code"))
    cb = env.client.get("/auth/google/callback", params={"code": "abc", "state": "forged-state"})
    assert _fragment(cb) == "google_error=failed"


def test_callback_without_flow_cookie_is_refused(env):
    env.monkeypatch.setattr(google_auth, "exchange_code", lambda c, v: pytest.fail("must not exchange the code"))
    cb = env.client.get("/auth/google/callback", params={"code": "abc", "state": "whatever"})
    assert _fragment(cb) == "google_error=expired"


def test_session_token_cannot_be_used_as_flow_cookie(env):
    with env.Session() as db:
        u = User(name="Anna", email="a@b.co", password_hash=None, email_verified=True)
        db.add(u)
        db.commit()
        session_token = token_for(u)
    env.client.cookies.set("tm_google_flow", session_token, path="/auth/google")
    cb = env.client.get("/auth/google/callback", params={"code": "abc", "state": "x"})
    assert _fragment(cb) == "google_error=expired"


def test_user_pressing_cancel_at_google(env):
    cb = env.client.get("/auth/google/callback", params={"error": "access_denied", "state": "x"})
    assert _fragment(cb) == "google_error=cancelled"


def test_callback_cannot_be_replayed_with_the_same_cookie(env):
    r = env.client.get("/auth/google/login")
    q = parse_qs(urlparse(r.headers["location"]).query)
    env.monkeypatch.setattr(google_auth, "exchange_code",
                            lambda c, v: {"id_token": _id_token(q["nonce"][0]), "access_token": "at"})
    first = env.client.get("/auth/google/callback", params={"code": "abc", "state": q["state"][0]})
    assert _fragment(first) == "google=ok"
    # the callback deleted the cookie: replaying the same URL has nothing to check against
    second = env.client.get("/auth/google/callback", params={"code": "abc", "state": q["state"][0]})
    assert _fragment(second) == "google_error=expired"


def test_google_rejecting_the_code_is_a_clean_failure(env):
    r = env.client.get("/auth/google/login")
    q = parse_qs(urlparse(r.headers["location"]).query)

    def boom(code, verifier):
        raise google_auth.GoogleAuthError("failed")
    env.monkeypatch.setattr(google_auth, "exchange_code", boom)
    cb = env.client.get("/auth/google/callback", params={"code": "bad", "state": q["state"][0]})
    assert _fragment(cb) == "google_error=failed"


def test_rate_limit_on_login(env):
    for _ in range(30):
        assert env.client.get("/auth/google/login").status_code == 303
    assert _fragment(env.client.get("/auth/google/login")) == "google_error=too_many"
