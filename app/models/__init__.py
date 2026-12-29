"""Importing this package registers every table on `Base.metadata`."""

from app.models import system

__all__ = ["system"]
