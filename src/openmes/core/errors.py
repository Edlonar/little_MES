"""Service-layer errors. Messages are translation keys, rendered by the caller."""

from typing import Any


class ServiceError(Exception):
    status_code = 400

    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


class NotFoundError(ServiceError):
    status_code = 404


class PermissionDeniedError(ServiceError):
    status_code = 403

    def __init__(self, key: str = "error.forbidden", **params: Any) -> None:
        super().__init__(key, **params)


class ConflictError(ServiceError):
    status_code = 409
