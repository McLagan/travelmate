"""Registration, sign-in, password reset, e-mail confirmation, password change and 'sign out everywhere'."""

import pytest

from app.models.user import AuthToken, User
from conftest import GOOD_PASSWORD, make_user


def token_from(link: str) -> str:
    return link.split("#token=", 1)[1]


def login(api, email, password):
    return api.client.post("/auth/login", data={"username": email, "password": password})


def register(api, email="new@example.com", name="New Person", password=GOOD_PASSWORD):
    return api.client.post("/auth/register", json={"name": name, "email": email, "password": password})


# ---------- registration ----------

def test_register_creates_an_account_and_sends_a_confirmation(api):
    r = register(api)
    assert r.status_code == 200
    with api.Session() as db:
        u = db.query(User).one()
        assert u.email == "new@example.com" and u.email_verified is False and u.password_hash != GOOD_PASSWORD
    assert [m[0] for m in api.outbox] == ["verify"]
    assert login(api, "new@example.com", GOOD_PASSWORD).status_code == 200      # signing in does not wait for confirmation


def test_register_answers_the_same_for_a_taken_email_and_mails_the_owner(api):
    make_user(api.Session, "taken@example.com")
    free = register(api, "free@example.com")
    taken = register(api, "taken@example.com")
    assert taken.status_code == free.status_code == 200 and taken.json() == free.json()
    assert ("taken", "taken@example.com") in api.outbox
    with api.Session() as db:
        assert db.query(User).filter(User.email == "taken@example.com").count() == 1


def test_register_email_is_case_insensitive(api):
    make_user(api.Session, "Mixed@Example.com")
    register(api, "MIXED@example.COM")
    with api.Session() as db:
        assert db.query(User).count() == 1


@pytest.mark.parametrize("password, why", [
    ("short1", "too short"),
    ("aaaaaaaaaaaa", "too simple"),
    ("password123", "too common"),
    ("1234567890", "too common"),
    ("x" * 80, "too long"),
    ("new.person@home", "contains the email"),
    ("Valentina Petrovic", "contains the name"),
])
def test_weak_passwords_are_refused(api, password, why):
    r = register(api, "new.person@example.com", "Valentina Petrovic", password)
    assert r.status_code == 400, (why, r.text)
    with api.Session() as db:
        assert db.query(User).count() == 0


def test_register_is_limited_per_ip(api):
    for i in range(10):
        assert register(api, f"u{i}@example.com").status_code == 200
    assert register(api, "u10@example.com").status_code == 429


# ---------- sign-in ----------

def test_login_with_right_and_wrong_password(api):
    make_user(api.Session, "me@example.com")
    ok = login(api, "me@example.com", GOOD_PASSWORD)
    assert ok.status_code == 200 and ok.json()["token_type"] == "bearer"
    assert api.client.get("/auth/me", headers={"Authorization": f"Bearer {ok.json()['access_token']}"}).json()["email"] \
        == "me@example.com"
    bad = login(api, "me@example.com", "wrong password here")
    assert bad.status_code == 401
    assert login(api, "nobody@example.com", GOOD_PASSWORD).status_code == 401
    assert bad.json() == login(api, "nobody@example.com", GOOD_PASSWORD).json()      # no hint whether the account exists


def test_login_email_is_case_insensitive(api):
    make_user(api.Session, "me@example.com")
    assert login(api, "ME@Example.com", GOOD_PASSWORD).status_code == 200


def test_five_wrong_passwords_lock_the_account_for_a_while(api):
    make_user(api.Session, "me@example.com")
    for _ in range(5):
        assert login(api, "me@example.com", "wrong password here").status_code == 401
    assert login(api, "me@example.com", GOOD_PASSWORD).status_code == 429       # even the right one now


def test_disabled_account_cannot_sign_in_or_use_an_old_token(api):
    uid, headers = make_user(api.Session, "off@example.com")
    assert api.client.get("/auth/me", headers=headers).status_code == 200
    with api.Session() as db:
        db.get(User, uid).is_active = False
        db.commit()
    assert login(api, "off@example.com", GOOD_PASSWORD).status_code == 401
    assert api.client.get("/auth/me", headers=headers).status_code == 401


def test_garbage_and_tampered_tokens_are_refused(api):
    _, headers = make_user(api.Session, "me@example.com")
    good = headers["Authorization"].split()[1]
    for bad in ("not-a-token", good[:-4] + "AAAA", good + "x", ""):
        assert api.client.get("/auth/me", headers={"Authorization": f"Bearer {bad}"}).status_code in (401, 403)


# ---------- forgot / reset password ----------

def test_forgot_password_answers_the_same_for_unknown_addresses(api):
    make_user(api.Session, "me@example.com")
    known = api.client.post("/auth/forgot-password", json={"email": "me@example.com"})
    unknown = api.client.post("/auth/forgot-password", json={"email": "nobody@example.com"})
    assert known.status_code == unknown.status_code == 200 and known.json() == unknown.json()
    assert [m[:2] for m in api.outbox] == [("reset", "me@example.com")]         # only the real account got a mail


def test_forgot_password_sends_no_mail_to_a_disabled_account(api):
    make_user(api.Session, "off@example.com", active=False)
    assert api.client.post("/auth/forgot-password", json={"email": "off@example.com"}).status_code == 200
    assert api.outbox == []


def test_forgot_password_is_limited_to_three_mails_per_address_and_five_requests_per_ip(api):
    make_user(api.Session, "me@example.com")
    for _ in range(4):
        assert api.client.post("/auth/forgot-password", json={"email": "me@example.com"}).status_code == 200
    assert len([m for m in api.outbox if m[0] == "reset"]) == 3                  # the 4th is answered but not mailed
    assert api.client.post("/auth/forgot-password", json={"email": "other@example.com"}).status_code == 200
    assert api.client.post("/auth/forgot-password", json={"email": "other2@example.com"}).status_code == 429


def _request_reset(api, email="me@example.com"):
    api.client.post("/auth/forgot-password", json={"email": email})
    return token_from(next(m[2] for m in reversed(api.outbox) if m[0] == "reset"))


def test_reset_password_flow_signs_out_old_sessions(api):
    _, old = make_user(api.Session, "me@example.com", verified=False)
    token = _request_reset(api)
    r = api.client.post("/auth/reset-password", json={"token": token, "password": "a brand new password"})
    assert r.status_code == 200
    assert api.client.get("/auth/me", headers=old).status_code == 401            # the old session is gone
    assert login(api, "me@example.com", GOOD_PASSWORD).status_code == 401
    new = login(api, "me@example.com", "a brand new password")
    assert new.status_code == 200
    me = api.client.get("/auth/me", headers={"Authorization": f"Bearer {new.json()['access_token']}"}).json()
    assert me["email_verified"] is True                                          # the link came to this inbox


def test_reset_link_works_once_only(api):
    make_user(api.Session, "me@example.com")
    token = _request_reset(api)
    assert api.client.post("/auth/reset-password", json={"token": token, "password": "a brand new password"}).status_code == 200
    again = api.client.post("/auth/reset-password", json={"token": token, "password": "another new password"})
    assert again.status_code == 400
    assert login(api, "me@example.com", "another new password").status_code == 401


def test_a_newer_reset_link_cancels_the_older_one(api):
    make_user(api.Session, "me@example.com")
    first = _request_reset(api)
    second = _request_reset(api)
    assert first != second
    assert api.client.post("/auth/reset-password", json={"token": first, "password": "a brand new password"}).status_code == 400
    assert api.client.post("/auth/reset-password", json={"token": second, "password": "a brand new password"}).status_code == 200


def test_reset_refuses_weak_passwords_and_keeps_the_link_usable_for_nothing_else(api):
    make_user(api.Session, "me@example.com")
    token = _request_reset(api)
    assert api.client.post("/auth/reset-password", json={"token": token, "password": "short"}).status_code == 400


def test_unknown_or_expired_reset_tokens_are_refused_with_one_message(api):
    make_user(api.Session, "me@example.com")
    token = _request_reset(api)
    unknown = api.client.post("/auth/reset-password", json={"token": "x" * 43, "password": "a brand new password"})
    from datetime import datetime, timedelta, timezone
    with api.Session() as db:
        row = db.query(AuthToken).one()
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    expired = api.client.post("/auth/reset-password", json={"token": token, "password": "a brand new password"})
    assert unknown.status_code == expired.status_code == 400 and unknown.json() == expired.json()


def test_only_the_hash_of_a_link_token_is_stored(api):
    make_user(api.Session, "me@example.com")
    token = _request_reset(api)
    with api.Session() as db:
        assert db.query(AuthToken).one().token_hash != token


def test_a_verification_token_cannot_reset_a_password(api):
    register(api, "new@example.com")
    verify_token = token_from(next(m[2] for m in api.outbox if m[0] == "verify"))
    r = api.client.post("/auth/reset-password", json={"token": verify_token, "password": "a brand new password"})
    assert r.status_code == 400


# ---------- e-mail confirmation ----------

def test_email_confirmation_link_confirms_once(api):
    register(api, "new@example.com")
    token = token_from(next(m[2] for m in api.outbox if m[0] == "verify"))
    assert api.client.post("/auth/verify-email", json={"token": token}).status_code == 200
    with api.Session() as db:
        assert db.query(User).one().email_verified is True
    assert api.client.post("/auth/verify-email", json={"token": token}).status_code == 400


def test_resend_verification_only_when_not_confirmed_and_limited(api):
    _, headers = make_user(api.Session, "me@example.com", verified=False)
    for _ in range(3):
        assert api.client.post("/auth/resend-verification", headers=headers).status_code == 200
    assert api.client.post("/auth/resend-verification", headers=headers).status_code == 429
    _, h2 = make_user(api.Session, "ok@example.com", verified=True)
    assert "already confirmed" in api.client.post("/auth/resend-verification", headers=h2).json()["message"]


# ---------- change password / sign out everywhere ----------

def test_change_password_signs_out_other_sessions_and_returns_a_fresh_token(api):
    _, headers = make_user(api.Session, "me@example.com")
    r = api.client.post("/auth/change-password", headers=headers,
                        json={"current_password": GOOD_PASSWORD, "new_password": "a brand new password"})
    assert r.status_code == 200
    assert api.client.get("/auth/me", headers=headers).status_code == 401
    fresh = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert api.client.get("/auth/me", headers=fresh).status_code == 200
    assert login(api, "me@example.com", "a brand new password").status_code == 200


def test_change_password_needs_the_current_one_and_a_different_new_one(api):
    _, headers = make_user(api.Session, "me@example.com")
    wrong = api.client.post("/auth/change-password", headers=headers,
                            json={"current_password": "not my password", "new_password": "a brand new password"})
    same = api.client.post("/auth/change-password", headers=headers,
                           json={"current_password": GOOD_PASSWORD, "new_password": GOOD_PASSWORD})
    assert wrong.status_code == 400 and same.status_code == 400
    assert api.client.get("/auth/me", headers=headers).status_code == 200


def test_guessing_the_current_password_is_limited(api):
    _, headers = make_user(api.Session, "me@example.com")
    for _ in range(5):
        assert api.client.post("/auth/change-password", headers=headers,
                               json={"current_password": "nope nope nope", "new_password": "a brand new password"}).status_code == 400
    assert api.client.post("/auth/change-password", headers=headers,
                           json={"current_password": GOOD_PASSWORD, "new_password": "a brand new password"}).status_code == 429


def test_logout_everywhere_keeps_only_the_returned_token(api):
    _, headers = make_user(api.Session, "me@example.com")
    r = api.client.post("/auth/logout-all", headers=headers)
    assert r.status_code == 200
    assert api.client.get("/auth/me", headers=headers).status_code == 401
    assert api.client.get("/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"}).status_code == 200
