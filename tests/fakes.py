import re

from app.services.ports.email_sender import Email, EmailDeliveryError

TOKEN_IN_LINK = re.compile(r"#token=([A-Za-z0-9_-]+)")


class FakeEmailSender:
    def __init__(self) -> None:
        self.sent: list[Email] = []
        self.failing = False

    async def send(self, email: Email) -> None:
        if self.failing:
            raise EmailDeliveryError("SMTPServerDisconnected")
        self.sent.append(email)


def token_in(email: Email) -> str:
    match = TOKEN_IN_LINK.search(email.body)
    assert match, "the email has no link"
    return match.group(1)
