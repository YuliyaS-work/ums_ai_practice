from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class Email:
    # Out of repr: the address is personal data and the body holds a one-time link.
    to: str = field(repr=False)
    subject: str
    body: str = field(repr=False)


class EmailDeliveryError(Exception):
    """Carries the failure's type name only: provider errors quote the recipient."""


class EmailSender(Protocol):
    async def send(self, email: Email) -> None:
        """Raise `EmailDeliveryError` when the message was not accepted."""
        ...
