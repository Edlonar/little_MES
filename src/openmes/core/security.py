"""Password hashing (Argon2id) and password policy."""

import secrets

from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

_hasher = PasswordHash((Argon2Hasher(),))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return _hasher.verify(password, password_hash)


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def password_policy_errors(password: str, min_length: int) -> list[str]:
    """Return translation keys describing why ``password`` is rejected."""
    errors = []
    if len(password) < min_length:
        errors.append("password.too_short")
    if password.isalpha() or password.isdigit():
        errors.append("password.needs_mix")
    return errors
