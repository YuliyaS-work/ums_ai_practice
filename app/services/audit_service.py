from collections.abc import Mapping
from uuid import UUID

from app.core.request_context import request_id_var
from app.db.unit_of_work import Database
from app.models.admin import AuditAction, AuditLog

BANNED_DETAIL_KEYS = frozenset(
    {
        "address",
        "birth_date",
        "email",
        "first_name",
        "last_name",
        "name",
        "password",
        "phone",
        "token",
        "username",
    }
)


def assert_no_personal_data(value: object) -> None:
    """Details carry ids and field names only."""
    if isinstance(value, Mapping):
        banned = BANNED_DETAIL_KEYS.intersection(str(key).lower() for key in value)
        if banned:
            raise ValueError(f"Personal data keys in audit details: {sorted(banned)}")
        for item in value.values():
            assert_no_personal_data(item)
    elif isinstance(value, list | tuple):
        for item in value:
            assert_no_personal_data(item)
    elif isinstance(value, str) and "@" in value:
        raise ValueError("Audit details must not contain email addresses")


class AuditService:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def record(
        self,
        *,
        action: AuditAction,
        actor_user_id: UUID,
        subject_type: str,
        subject_id: UUID | None,
        trainer_id: UUID | None = None,
        details: Mapping[str, object] | None = None,
        request_id: str | None = None,
        impersonated_user_id: UUID | None = None,
        ip_hash: str | None = None,
    ) -> None:
        """Joins the caller's transaction, so the row commits or rolls back with the change."""
        payload = dict(details or {})
        assert_no_personal_data(payload)
        async with self._db.transaction() as session:
            session.add(
                AuditLog(
                    action=action,
                    actor_user_id=actor_user_id,
                    impersonated_user_id=impersonated_user_id,
                    subject_type=subject_type,
                    subject_id=subject_id,
                    trainer_id=trainer_id,
                    details=payload,
                    request_id=request_id or request_id_var.get(),
                    ip_hash=ip_hash,
                )
            )
            await session.flush()
