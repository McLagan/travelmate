"""
User model for authentication and profiles
"""

from sqlalchemy import Column, Integer, String, Boolean, DateTime, Text, ForeignKey, UniqueConstraint
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship

from app.database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    name = Column(String, nullable=False)
    # empty for accounts that only sign in with Google (they can set a password with "Forgot password")
    password_hash = Column(String)
    is_active = Column(Boolean, default=True)
    # bumped on password change / reset: every token issued before stops working
    token_version = Column(Integer, nullable=False, default=0, server_default="0")
    email_verified = Column(Boolean, nullable=False, default=False, server_default="false")
    # admin area (/admin). Set by hand in the database: UPDATE users SET is_admin = true WHERE email = '...'
    is_admin = Column(Boolean, nullable=False, default=False, server_default="false")

    # Profile information
    avatar_url = Column(String)  # URL to profile image
    bio = Column(Text)  # User bio/description

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    routes = relationship("Route", back_populates="user")
    visited_countries = relationship("VisitedCountry", back_populates="user")
    user_places = relationship("UserPlace", back_populates="user")
    identities = relationship("UserIdentity", cascade="all, delete-orphan")

    @property
    def has_password(self) -> bool:
        return bool(self.password_hash)


class AuthToken(Base):
    """One-time link tokens (password reset, email verification). Only the SHA-256 of the token is stored."""
    __tablename__ = "auth_tokens"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    purpose = Column(String(16), nullable=False)          # "reset" | "verify"
    token_hash = Column(String(64), nullable=False, unique=True, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class UserIdentity(Base):
    """A sign-in method linked to a user (Google today; Apple etc. later). (provider, subject) is unique."""
    __tablename__ = "user_identities"
    __table_args__ = (UniqueConstraint("provider", "subject", name="uq_identity_provider_subject"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    provider = Column(String(16), nullable=False)        # "google"
    subject = Column(String(255), nullable=False)        # the provider's stable id of the person ("sub")
    email = Column(String)                               # address at the time of linking (for information)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
