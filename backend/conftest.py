"""
Shared test setup: an in-memory database, the API without any outside service (no e-mail, no Google, no OSRM),
and small helpers. Nothing here touches the network or a real database.
"""

import os
from types import SimpleNamespace

# must be set before the app is imported (settings are read at import time)
os.environ.setdefault("SECRET_KEY", "test-secret-key-test-secret-key-0123456789")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (registers every table)
from app.database import Base, get_db
from app.models.user import User
from app.routers import auth as auth_router
from app.routers import routes as routes_router
from app.routers import sharing as sharing_router
from app.services import mailer
from app.utils import ratelimit
from app.utils.auth import hash_password, pwd_context, token_for

# bcrypt at production cost makes every test that creates a user take ~0.3 s; tests do not need that
pwd_context.update(bcrypt__rounds=4)

GOOD_PASSWORD = "correct horse battery"


@pytest.fixture()
def db_env():
    """A fresh empty database per test."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _foreign_keys_on(dbapi_connection, _record):
        # SQLite ignores foreign keys (and ON DELETE CASCADE) unless asked; Postgres, the real database, does not
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(bind=engine)
    ratelimit._hits.clear()
    yield SimpleNamespace(engine=engine, Session=sessionmaker(bind=engine, autocommit=False, autoflush=False))
    engine.dispose()


@pytest.fixture()
def api(db_env, monkeypatch):
    """The auth, routes and sharing APIs on that database. api.outbox collects what would have been e-mailed."""
    app = FastAPI()
    app.include_router(auth_router.router, prefix="/auth")
    app.include_router(routes_router.router, prefix="/routes")
    app.include_router(sharing_router.router, prefix="/sharing")

    def _db():
        db = db_env.Session()
        try:
            yield db
        finally:
            db.close()
    app.dependency_overrides[get_db] = _db

    outbox = []
    monkeypatch.setattr(mailer, "send_mail", lambda to, subject, text: outbox.append(("mail", to, subject, text)))
    monkeypatch.setattr(mailer, "verify_email_mail",
                        lambda to, name, link, hours: outbox.append(("verify", to, link)))
    monkeypatch.setattr(mailer, "password_reset_mail",
                        lambda to, name, link, minutes: outbox.append(("reset", to, link)))
    monkeypatch.setattr(mailer, "someone_registered_mail", lambda to: outbox.append(("taken", to)))

    return SimpleNamespace(client=TestClient(app), outbox=outbox, Session=db_env.Session)


def make_user(Session, email, name="Test User", password=GOOD_PASSWORD, verified=True, active=True):
    """Insert a user and return (id, auth headers)."""
    with Session() as db:
        u = User(name=name, email=email.lower(), password_hash=hash_password(password) if password else None,
                 email_verified=verified, is_active=active)
        db.add(u)
        db.commit()
        db.refresh(u)
        return u.id, {"Authorization": f"Bearer {token_for(u)}"}


def trip_body(name="Summer trip", **extra):
    return {"name": name, "waypoints": [
        {"name": "Subotica", "latitude": 46.1, "longitude": 19.67},
        {"name": "Bari", "latitude": 41.12, "longitude": 16.87},
    ], **extra}
