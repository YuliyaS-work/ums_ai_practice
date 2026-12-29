from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Money:
    amount_cents: int
    currency: Literal["usd"] = "usd"

    def __post_init__(self) -> None:
        if not isinstance(self.amount_cents, int) or isinstance(self.amount_cents, bool):
            raise TypeError("amount_cents must be an int")
        if self.amount_cents < 0:
            raise ValueError("amount_cents must not be negative")

    def __add__(self, other: "Money") -> "Money":
        return Money(self.amount_cents + other.amount_cents, self.currency)
