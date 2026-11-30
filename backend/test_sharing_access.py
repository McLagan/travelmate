"""
Who may see, change and delete a trip: owner / editor / viewer / stranger, invitations, version conflicts.
These are the rules that protect people's data from each other, so every one of them has a test.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.models.route import Route, RouteMember
from conftest import make_user, trip_body


@pytest.fixture()
def world(api):
    """An owner with one trip, plus an editor-to-be, a viewer-to-be and a stranger."""
    S = api.Session
    owner, h_owner = make_user(S, "owner@example.com", "Olga Owner")
    editor, h_editor = make_user(S, "editor@example.com", "Eddie Editor")
    viewer, h_viewer = make_user(S, "viewer@example.com", "Vera Viewer")
    stranger, h_stranger = make_user(S, "stranger@example.com", "Sam Stranger")
    r = api.client.post("/routes/", json=trip_body(), headers=h_owner)
    assert r.status_code == 201, r.text
    return type("World", (), dict(
        api=api, client=api.client, S=S, trip=r.json()["id"],
        owner=owner, editor=editor, viewer=viewer, stranger=stranger,
        h_owner=h_owner, h_editor=h_editor, h_viewer=h_viewer, h_stranger=h_stranger))


def invite(w, email, role):
    r = w.client.post(f"/sharing/routes/{w.trip}/members", json={"email": email, "role": role}, headers=w.h_owner)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def accept(w, member_id, headers):
    r = w.client.post(f"/sharing/invitations/{member_id}/accept", headers=headers)
    assert r.status_code == 200, r.text


@pytest.fixture()
def shared(world):
    """The trip shared with an editor and a viewer, both accepted."""
    accept(world, invite(world, "editor@example.com", "editor"), world.h_editor)
    accept(world, invite(world, "viewer@example.com", "viewer"), world.h_viewer)
    return world


# ---------- strangers and anonymous callers ----------

def test_anonymous_requests_are_refused(world):
    for method, url in (("get", "/routes/"), ("get", f"/routes/{world.trip}"),
                        ("put", f"/routes/{world.trip}"), ("delete", f"/routes/{world.trip}"),
                        ("get", f"/sharing/routes/{world.trip}/members")):
        r = getattr(world.client, method)(url)
        assert r.status_code in (401, 403), (method, url, r.status_code)


def test_a_stranger_gets_404_not_403_so_the_trip_does_not_leak(world):
    h = world.h_stranger
    assert world.client.get(f"/routes/{world.trip}", headers=h).status_code == 404
    assert world.client.put(f"/routes/{world.trip}", json={"name": "mine now"}, headers=h).status_code == 404
    assert world.client.delete(f"/routes/{world.trip}", headers=h).status_code == 404
    assert world.client.get(f"/sharing/routes/{world.trip}/members", headers=h).status_code == 404
    assert world.client.get(f"/sharing/routes/{world.trip}/version", headers=h).status_code == 404
    # ... and the trip is untouched
    with world.S() as db:
        assert db.get(Route, world.trip).name == "Summer trip"


def test_trip_list_shows_only_my_trips(world):
    assert world.client.get("/routes/", headers=world.h_stranger).json()["routes"] == []
    assert [r["id"] for r in world.client.get("/routes/", headers=world.h_owner).json()["routes"]] == [world.trip]


# ---------- invitations ----------

def test_pending_invitation_gives_no_access(world):
    invite(world, "editor@example.com", "editor")
    assert world.client.get(f"/routes/{world.trip}", headers=world.h_editor).status_code == 404
    assert world.client.get("/routes/", headers=world.h_editor).json()["routes"] == []
    inv = world.client.get("/sharing/invitations", headers=world.h_editor).json()
    assert len(inv) == 1 and inv[0]["route_id"] == world.trip and inv[0]["role"] == "editor"


def test_invitation_sends_one_mail_to_the_invited_person(world):
    invite(world, "editor@example.com", "editor")
    mails = [m for m in world.api.outbox if m[0] == "mail"]
    assert len(mails) == 1 and mails[0][1] == "editor@example.com"


def test_accepting_gives_the_trip_to_the_list_with_the_role(shared):
    mine = shared.client.get("/routes/", headers=shared.h_editor).json()
    assert [(r["id"], r["my_role"]) for r in mine["routes"]] == [(shared.trip, "editor")]
    assert mine["total"] == 1
    assert shared.client.get(f"/routes/{shared.trip}", headers=shared.h_viewer).json()["my_role"] == "viewer"


def test_declined_invitation_gives_no_access(world):
    mid = invite(world, "editor@example.com", "editor")
    assert world.client.post(f"/sharing/invitations/{mid}/decline", headers=world.h_editor).status_code == 204
    assert world.client.get(f"/routes/{world.trip}", headers=world.h_editor).status_code == 404
    # a declined invitation cannot be accepted afterwards
    assert world.client.post(f"/sharing/invitations/{mid}/accept", headers=world.h_editor).status_code == 404


def test_someone_else_cannot_accept_my_invitation(world):
    mid = invite(world, "editor@example.com", "editor")
    assert world.client.post(f"/sharing/invitations/{mid}/accept", headers=world.h_stranger).status_code == 404
    assert world.client.get(f"/routes/{world.trip}", headers=world.h_stranger).status_code == 404


def test_invitation_expires_after_14_days(world):
    mid = invite(world, "editor@example.com", "editor")
    with world.S() as db:
        m = db.get(RouteMember, mid)
        m.created_at = datetime.now(timezone.utc) - timedelta(days=15)
        db.commit()
    assert world.client.get("/sharing/invitations", headers=world.h_editor).json() == []
    assert world.client.post(f"/sharing/invitations/{mid}/accept", headers=world.h_editor).status_code == 404


def test_only_the_owner_can_invite_or_manage_people(shared):
    body = {"email": "stranger@example.com", "role": "viewer"}
    for h in (shared.h_editor, shared.h_viewer, shared.h_stranger):
        r = shared.client.post(f"/sharing/routes/{shared.trip}/members", json=body, headers=h)
        assert r.status_code in (403, 404)
    members = shared.client.get(f"/sharing/routes/{shared.trip}/members", headers=shared.h_owner).json()["members"]
    editor_row = next(m for m in members if m["role"] == "editor")
    r = shared.client.patch(f"/sharing/routes/{shared.trip}/members/{editor_row['id']}", json={"role": "viewer"},
                            headers=shared.h_editor)
    assert r.status_code == 403


def test_inviting_unknown_inactive_or_yourself_is_refused(world):
    make_user(world.S, "gone@example.com", active=False)
    for email, code in (("nobody@example.com", 404), ("gone@example.com", 404), ("owner@example.com", 400)):
        r = world.client.post(f"/sharing/routes/{world.trip}/members", json={"email": email, "role": "editor"},
                              headers=world.h_owner)
        assert r.status_code == code, (email, r.status_code)


def test_inviting_is_limited_per_day(world):
    for i in range(20):
        make_user(world.S, f"p{i}@example.com")
        assert world.client.post(f"/sharing/routes/{world.trip}/members",
                                 json={"email": f"p{i}@example.com", "role": "viewer"},
                                 headers=world.h_owner).status_code == 201
    make_user(world.S, "p20@example.com")
    r = world.client.post(f"/sharing/routes/{world.trip}/members", json={"email": "p20@example.com", "role": "viewer"},
                          headers=world.h_owner)
    assert r.status_code == 429


def test_member_list_hides_emails_and_pending_people_from_members(shared):
    make_user(shared.S, "pending@example.com", "Pat Pending")
    invite(shared, "pending@example.com", "viewer")
    owner_view = shared.client.get(f"/sharing/routes/{shared.trip}/members", headers=shared.h_owner).json()
    assert {m["status"] for m in owner_view["members"]} == {"accepted", "pending"}
    assert all(m["email"] for m in owner_view["members"])
    member_view = shared.client.get(f"/sharing/routes/{shared.trip}/members", headers=shared.h_viewer).json()
    assert {m["status"] for m in member_view["members"]} == {"accepted"}
    assert all(m["email"] is None for m in member_view["members"])
    assert member_view["owner"]["email"] is None


# ---------- what each role may do ----------

def test_viewer_can_read_but_not_change_or_delete(shared):
    assert shared.client.get(f"/routes/{shared.trip}", headers=shared.h_viewer).status_code == 200
    r = shared.client.put(f"/routes/{shared.trip}", json={"name": "hacked"}, headers=shared.h_viewer)
    assert r.status_code == 403
    assert shared.client.delete(f"/routes/{shared.trip}", headers=shared.h_viewer).status_code == 403
    with shared.S() as db:
        assert db.get(Route, shared.trip).name == "Summer trip"


def test_editor_can_change_but_not_delete(shared):
    r = shared.client.put(f"/routes/{shared.trip}", json={"name": "Renamed by editor"}, headers=shared.h_editor)
    assert r.status_code == 200 and r.json()["name"] == "Renamed by editor"
    assert r.json()["updated_by_name"] == "Eddie Editor"
    assert shared.client.delete(f"/routes/{shared.trip}", headers=shared.h_editor).status_code == 403
    with shared.S() as db:
        assert db.get(Route, shared.trip) is not None


def test_only_the_owner_can_delete(shared):
    assert shared.client.delete(f"/routes/{shared.trip}", headers=shared.h_owner).status_code == 204
    assert shared.client.get(f"/routes/{shared.trip}", headers=shared.h_editor).status_code == 404
    with shared.S() as db:
        assert db.query(RouteMember).filter(RouteMember.route_id == shared.trip).count() == 0


def test_editor_cannot_change_the_owners_car(shared):
    shared.client.put(f"/routes/{shared.trip}", json={"car_id": 5}, headers=shared.h_owner)
    shared.client.put(f"/routes/{shared.trip}", json={"car_id": 9}, headers=shared.h_editor)
    with shared.S() as db:
        assert db.get(Route, shared.trip).car_id == 5


def test_changing_a_role_takes_effect(shared):
    members = shared.client.get(f"/sharing/routes/{shared.trip}/members", headers=shared.h_owner).json()["members"]
    editor_row = next(m for m in members if m["role"] == "editor")
    r = shared.client.patch(f"/sharing/routes/{shared.trip}/members/{editor_row['id']}", json={"role": "viewer"},
                            headers=shared.h_owner)
    assert r.status_code == 200
    assert shared.client.put(f"/routes/{shared.trip}", json={"name": "x"}, headers=shared.h_editor).status_code == 403


# ---------- leaving and removing ----------

def test_member_can_leave_and_loses_access(shared):
    assert shared.client.post(f"/sharing/routes/{shared.trip}/leave", headers=shared.h_viewer).status_code == 204
    assert shared.client.get(f"/routes/{shared.trip}", headers=shared.h_viewer).status_code == 404


def test_owner_can_remove_a_member_but_a_member_cannot_remove_another(shared):
    members = shared.client.get(f"/sharing/routes/{shared.trip}/members", headers=shared.h_owner).json()["members"]
    editor_row = next(m for m in members if m["role"] == "editor")
    viewer_row = next(m for m in members if m["role"] == "viewer")
    # the viewer tries to remove the editor
    r = shared.client.delete(f"/sharing/routes/{shared.trip}/members/{editor_row['id']}", headers=shared.h_viewer)
    assert r.status_code == 404
    assert shared.client.get(f"/routes/{shared.trip}", headers=shared.h_editor).status_code == 200
    # the owner removes the viewer
    r = shared.client.delete(f"/sharing/routes/{shared.trip}/members/{viewer_row['id']}", headers=shared.h_owner)
    assert r.status_code == 204
    assert shared.client.get(f"/routes/{shared.trip}", headers=shared.h_viewer).status_code == 404


# ---------- versions: two people saving at once ----------

def test_save_with_the_current_version_works_and_bumps_it(world):
    v1 = world.client.get(f"/routes/{world.trip}", headers=world.h_owner).json()["version"]
    r = world.client.put(f"/routes/{world.trip}", json={"name": "v2", "version": v1}, headers=world.h_owner)
    assert r.status_code == 200 and r.json()["version"] == v1 + 1


def test_save_based_on_an_old_version_is_refused_with_409(shared):
    v1 = shared.client.get(f"/routes/{shared.trip}", headers=shared.h_editor).json()["version"]
    assert shared.client.put(f"/routes/{shared.trip}", json={"name": "owner first", "version": v1},
                             headers=shared.h_owner).status_code == 200
    r = shared.client.put(f"/routes/{shared.trip}", json={"name": "editor late", "version": v1},
                          headers=shared.h_editor)
    assert r.status_code == 409 and "Olga Owner" in r.json()["detail"]
    with shared.S() as db:
        assert db.get(Route, shared.trip).name == "owner first"


def test_version_check_endpoint_tells_who_saved_last(shared):
    shared.client.put(f"/routes/{shared.trip}", json={"name": "by editor"}, headers=shared.h_editor)
    v = shared.client.get(f"/sharing/routes/{shared.trip}/version", headers=shared.h_owner).json()
    assert v["updated_by_name"] == "Eddie Editor" and v["updated_by_me"] is False
