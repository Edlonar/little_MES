import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from openmes.core.db import Base, Timestamps, UUIDPrimaryKey
from openmes.users.permissions import Permission, Role, has_permission


class Site(UUIDPrimaryKey, Timestamps, Base):
    """ISA-95 site. Every business record carries a site id (ADR-05)."""

    __tablename__ = "site"

    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    default_language: Mapped[str] = mapped_column(String(16), default="en")


class User(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "user_account"

    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("site.id"), index=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    full_name: Mapped[str] = mapped_column(String(200), default="")
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(32), default=Role.OPERATOR.value)
    preferred_language: Mapped[str | None] = mapped_column(String(16), default=None)
    is_active: Mapped[bool] = mapped_column(default=True)
    failed_login_count: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime | None] = mapped_column(default=None)
    must_change_password: Mapped[bool] = mapped_column(default=False)
    # "local" for now; "ldap" will come in V1 (EF-ADM-06).
    auth_source: Mapped[str] = mapped_column(String(16), default="local")

    site: Mapped[Site] = relationship(lazy="joined")

    def can(self, permission: Permission) -> bool:
        return self.is_active and has_permission(self.role, permission)

    def audit_snapshot(self) -> dict[str, object]:
        """Fields recorded in the audit trail (never the password hash)."""
        return {
            "username": self.username,
            "full_name": self.full_name,
            "role": self.role,
            "preferred_language": self.preferred_language,
            "is_active": self.is_active,
        }
