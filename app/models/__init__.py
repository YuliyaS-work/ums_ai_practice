"""Importing this package registers every table on `Base.metadata`."""

from app.models import identity, system

__all__ = ["identity", "system"]
