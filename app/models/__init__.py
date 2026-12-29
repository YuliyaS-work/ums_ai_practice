"""Importing this package registers every table on `Base.metadata`."""

from app.models import admin, identity, system

__all__ = ["admin", "identity", "system"]
