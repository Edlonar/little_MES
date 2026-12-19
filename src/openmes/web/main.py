"""ASGI entry point: ``uvicorn openmes.web.main:create_app --factory``."""

from openmes.web.app import create_app

__all__ = ["create_app"]
