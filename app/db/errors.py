from sqlalchemy.exc import IntegrityError


def violated_constraint(err: IntegrityError) -> str | None:
    """The constraint name as PostgreSQL reported it to asyncpg."""
    return getattr(getattr(err.orig, "__cause__", None), "constraint_name", None)
