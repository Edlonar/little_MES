"""Authentication backends (ADR-10).

Only local accounts exist in the MVP. LDAP / Active Directory (V1) will be another
backend selected by ``User.auth_source``, without changes to business modules.
"""

from typing import Protocol

from openmes.core.security import verify_password
from openmes.users.models import User


class AuthBackend(Protocol):
    name: str

    def verify(self, user: User, password: str) -> bool:
        """Return True when ``password`` is valid for ``user``."""
        ...


class LocalAuthBackend:
    name = "local"

    def verify(self, user: User, password: str) -> bool:
        return verify_password(password, user.password_hash)


BACKENDS: dict[str, AuthBackend] = {"local": LocalAuthBackend()}


def backend_for(user: User) -> AuthBackend | None:
    return BACKENDS.get(user.auth_source)
