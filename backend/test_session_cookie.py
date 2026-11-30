"""
The browser session: an httpOnly cookie instead of a token in localStorage, the X-Requested-With check that
protects cookie-authenticated requests from other sites, Bearer tokens for API clients, and PyJWT strictness.
"""

from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app.config import settings
from app.utils.auth import SESSION_COOKIE, SIGNED_IN_COOKIE
from conftest import GOOD_PASSWORD, make_user, trip_body

BROWSER = {"X-Requested-With": "XMLHttpRequest"}


def login(api, email="me@example.com", password=GOOD_PASSWORD, headers=None):
    return api.client.post("/auth/login", data={"username": email, "password": password}, headers=headers or {})


def cookie_line(response, name=SESSION_COOKIE):
    return next((c for c in response.headers.get_list("set-cookie") if c.startswith(f"{name}=")), None)


# ---------- signing in ----------

def test_login_sets_an_httponly_cookie_and_our_pages_get_no_token_in_the_body(api):
    make_user(api.Session, "me@example.com")
    r = login(api, headers=BROWSER)
    assert r.status_code == 200 and r.json()["access_token"] is None
    line = cookie_line(r).lower()
    assert "httponly" in line and "samesite=lax" in line and "path=/" in line
    assert f"max-age={settings.ACCESS_TOKEN_EXPIRE_HOURS * 3600}" in line
    twin = cookie_line(r, SIGNED_IN_COOKIE).lower()                       # readable by the page, carries no secret
    assert twin.startswith("tm_signed_in=1") and "httponly" not in twin and "samesite=lax" in twin
    assert api.client.get("/auth/me").json()["email"] == "me@example.com"     # the browser sends the cookie by itself


def test_api_clients_still_get_a_bearer_token(api):
    make_user(api.Session, "me@example.com")
    r = login(api)                                                          # no X-Requested-With: not one of our pages
    token = r.json()["access_token"]
    assert token and cookie_line(r)
    api.client.cookies.clear()
    assert api.client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_secure_flag_follows_the_site_address(api, monkeypatch):
    make_user(api.Session, "me@example.com")
    assert "secure" not in cookie_line(login(api)).lower().replace("samesite", "")         # http://localhost (development)
    monkeypatch.setattr(settings, "APP_BASE_URL", "https://mandry.live")
    assert "; secure" in cookie_line(login(api)).lower()


def test_wrong_password_sets_no_cookie(api):
    make_user(api.Session, "me@example.com")
    r = login(api, password="not the password")
    assert r.status_code == 401 and cookie_line(r) is None
    assert api.client.get("/auth/me").status_code == 401


# ---------- protection of cookie-authenticated requests (CSRF) ----------

@pytest.fixture()
def signed_in(api):
    make_user(api.Session, "me@example.com")
    assert login(api, headers=BROWSER).status_code == 200
    return api


def test_reading_with_the_cookie_needs_no_extra_header(signed_in):
    assert signed_in.client.get("/routes/").status_code == 200


@pytest.mark.parametrize("method, url", [
    ("POST", "/routes/"), ("PUT", "/routes/1"), ("DELETE", "/routes/1"),
    ("PATCH", "/sharing/routes/1/members/1"), ("POST", "/auth/change-password"), ("POST", "/auth/logout-all"),
])
def test_changing_data_with_only_the_cookie_is_refused(signed_in, method, url):
    """What a page of another site can do: the browser adds the cookie, but not our header."""
    r = signed_in.client.request(method, url, json={"name": "x", "role": "viewer"})
    assert r.status_code == 403 and "X-Requested-With" in r.json()["detail"]


def test_creating_a_trip_with_the_cookie_and_our_header_works(signed_in):
    r = signed_in.client.post("/routes/", json=trip_body(), headers=BROWSER)
    assert r.status_code == 201
    assert signed_in.client.delete(f"/routes/{r.json()['id']}", headers=BROWSER).status_code == 204


def test_the_header_must_have_exactly_our_value(signed_in):
    for value in ("fetch", "xmlhttprequest ", ""):
        r = signed_in.client.post("/routes/", json=trip_body(), headers={"X-Requested-With": value})
        assert r.status_code == 403, value


def test_the_header_is_not_needed_with_a_bearer_token(api):
    _, headers = make_user(api.Session, "api@example.com")
    assert api.client.post("/routes/", json=trip_body(), headers=headers).status_code == 201


def test_a_bearer_header_wins_over_the_cookie(signed_in):
    r = signed_in.client.get("/auth/me", headers={"Authorization": "Bearer garbage"})
    assert r.status_code == 401


# ---------- signing out ----------

def test_logout_removes_the_cookie(signed_in):
    r = signed_in.client.post("/auth/logout", headers=BROWSER)
    assert r.status_code == 200
    assert 'tm_session=""' in cookie_line(r) or "max-age=0" in cookie_line(r).lower()
    assert 'tm_signed_in=""' in cookie_line(r, SIGNED_IN_COOKIE) or "max-age=0" in cookie_line(r, SIGNED_IN_COOKIE).lower()
    assert signed_in.client.get("/auth/me").status_code == 401


def test_logout_from_another_site_is_refused_and_the_session_stays(signed_in):
    assert signed_in.client.post("/auth/logout").status_code == 403
    assert signed_in.client.get("/auth/me").status_code == 200


def test_logout_without_a_session_is_harmless(api):
    assert api.client.post("/auth/logout").status_code == 200


# ---------- changing the password / signing out everywhere / reset ----------

def test_change_password_gives_this_browser_a_new_cookie_and_cancels_the_old_one(signed_in):
    old = signed_in.client.cookies.get(SESSION_COOKIE)
    r = signed_in.client.post("/auth/change-password", headers=BROWSER,
                              json={"current_password": GOOD_PASSWORD, "new_password": "a brand new password"})
    assert r.status_code == 200 and r.json()["access_token"] is None
    new = signed_in.client.cookies.get(SESSION_COOKIE)
    assert new and new != old
    assert signed_in.client.get("/auth/me").status_code == 200
    assert signed_in.client.get("/auth/me", headers={"Authorization": f"Bearer {old}"}).status_code == 401


def test_logout_everywhere_keeps_this_browser_signed_in_and_ends_the_other_sessions(signed_in):
    other_device = signed_in.client.cookies.get(SESSION_COOKIE)
    assert signed_in.client.post("/auth/logout-all", headers=BROWSER).status_code == 200
    assert signed_in.client.get("/auth/me").status_code == 200
    assert signed_in.client.get("/auth/me", headers={"Authorization": f"Bearer {other_device}"}).status_code == 401


def test_password_reset_removes_the_cookie_of_this_browser(signed_in):
    signed_in.client.post("/auth/forgot-password", json={"email": "me@example.com"})
    token = next(m[2] for m in signed_in.outbox if m[0] == "reset").split("#token=")[1]
    r = signed_in.client.post("/auth/reset-password", json={"token": token, "password": "a brand new password"})
    assert r.status_code == 200 and cookie_line(r)
    assert signed_in.client.get("/auth/me").status_code == 401


# ---------- tokens: what is accepted ----------

def cookie_with(api, **claims):
    payload = {"sub": "me@example.com", "ver": 0, "exp": datetime.now(timezone.utc) + timedelta(hours=1), **claims}
    return payload


@pytest.mark.parametrize("what", ["tampered", "expired", "no_exp", "other_secret", "alg_none", "has_aud", "no_sub"])
def test_bad_session_cookies_are_refused(api, what):
    make_user(api.Session, "me@example.com")
    good = cookie_with(api)
    if what == "tampered":
        token = jwt.encode(good, settings.SECRET_KEY, algorithm="HS256")[:-3] + "abc"
    elif what == "expired":
        token = jwt.encode({**good, "exp": datetime.now(timezone.utc) - timedelta(minutes=1)}, settings.SECRET_KEY, algorithm="HS256")
    elif what == "no_exp":
        token = jwt.encode({k: v for k, v in good.items() if k != "exp"}, settings.SECRET_KEY, algorithm="HS256")
    elif what == "other_secret":
        token = jwt.encode(good, "another-secret-key-another-secret-key-01", algorithm="HS256")
    elif what == "alg_none":
        token = jwt.encode(good, None, algorithm="none")
    elif what == "has_aud":                                    # e.g. the Google sign-in cookie must never work as a session
        token = jwt.encode({**good, "aud": "tm-google-flow"}, settings.SECRET_KEY, algorithm="HS256")
    else:
        token = jwt.encode({k: v for k, v in good.items() if k != "sub"}, settings.SECRET_KEY, algorithm="HS256")
    api.client.cookies.set(SESSION_COOKIE, token)
    assert api.client.get("/auth/me").status_code == 401
    assert api.client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_a_valid_cookie_is_accepted_and_an_old_version_is_not(api):
    uid, _ = make_user(api.Session, "me@example.com")
    api.client.cookies.set(SESSION_COOKIE, jwt.encode(cookie_with(api), settings.SECRET_KEY, algorithm="HS256"))
    assert api.client.get("/auth/me").status_code == 200
    api.client.cookies.set(SESSION_COOKIE, jwt.encode(cookie_with(api, ver=5), settings.SECRET_KEY, algorithm="HS256"))
    assert api.client.get("/auth/me").status_code == 401
