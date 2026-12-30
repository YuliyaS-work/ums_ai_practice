import secrets
import smtplib
from email.message import EmailMessage
from typing import Any, ClassVar

import pytest

from app.core.config import Settings
from app.integrations.smtp_email import SmtpEmailSender
from app.services.ports.email_sender import Email, EmailDeliveryError


class FakeSMTP:
    instances: ClassVar[list["FakeSMTP"]] = []
    failure: ClassVar[Exception | None] = None

    def __init__(self, host: str, port: int, timeout: float) -> None:
        self.address, self.timeout = (host, port), timeout
        self.calls: list[str] = []
        self.sent: list[EmailMessage] = []
        FakeSMTP.instances.append(self)

    def __enter__(self) -> "FakeSMTP":
        return self

    def __exit__(self, *args: object) -> None:
        self.calls.append("quit")

    def starttls(self, *, context: Any) -> None:
        self.calls.append("starttls")

    def login(self, user: str, password: str) -> None:
        self.calls.append("login")

    def send_message(self, message: EmailMessage) -> None:
        if FakeSMTP.failure:
            raise FakeSMTP.failure
        self.sent.append(message)


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeSMTP.instances, FakeSMTP.failure = [], None
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)


MESSAGE = Email(to="ann@example.com", subject="Hello", body="Body text\n")


async def test_sends_a_plain_text_message() -> None:
    await SmtpEmailSender("localhost", 1025, "no-reply@example.com").send(MESSAGE)
    [server] = FakeSMTP.instances
    [sent] = server.sent
    assert server.address == ("localhost", 1025)
    assert server.calls == ["quit"]
    assert (sent["From"], sent["To"], sent["Subject"]) == (
        "no-reply@example.com",
        "ann@example.com",
        "Hello",
    )
    assert sent.get_content() == "Body text\n"


async def test_encrypts_before_signing_in() -> None:
    sender = SmtpEmailSender(
        "mail.example.com",
        587,
        "no-reply@example.com",
        starttls=True,
        username="mailer",
        password=secrets.token_urlsafe(16),
    )
    await sender.send(MESSAGE)
    assert FakeSMTP.instances[0].calls == ["starttls", "login", "quit"]


async def test_a_failure_does_not_carry_the_address() -> None:
    FakeSMTP.failure = smtplib.SMTPRecipientsRefused({MESSAGE.to: (550, b"no such user")})
    with pytest.raises(EmailDeliveryError) as err:
        await SmtpEmailSender("localhost", 1025, "no-reply@example.com").send(MESSAGE)
    assert str(err.value) == "SMTPRecipientsRefused"
    assert err.value.__cause__ is None
    assert err.value.__suppress_context__


def test_an_email_keeps_its_contents_out_of_repr() -> None:
    assert MESSAGE.to not in repr(MESSAGE)
    assert MESSAGE.body not in repr(MESSAGE)


def settings(**overrides: object) -> Settings:
    values: dict[str, object] = {"jwt_secret": secrets.token_urlsafe(48), **overrides}
    return Settings(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1"])
def test_a_local_mail_server_needs_no_encryption(host: str) -> None:
    assert settings(smtp_host=host).smtp_starttls is False


def test_a_remote_mail_server_requires_encryption() -> None:
    with pytest.raises(ValueError, match="UMS_SMTP_STARTTLS"):
        settings(smtp_host="mail.example.com")
    remote = remote_mail_settings()
    assert remote.smtp_starttls


def remote_mail_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "smtp_host": "mail.example.com",
        "smtp_starttls": True,
        "app_base_url": "https://app.example.com",
        **overrides,
    }
    return settings(**values)


@pytest.mark.parametrize(
    "url", ["http://app.example.com", "ftp://localhost", "localhost:3000", "https://"]
)
def test_links_to_another_host_require_https(url: str) -> None:
    with pytest.raises(ValueError, match="UMS_APP_BASE_URL"):
        settings(app_base_url=url)


@pytest.mark.parametrize("url", ["http://localhost:3000", "https://127.0.0.1", "http://[::1]:80"])
def test_a_remote_mail_server_refuses_local_links(url: str) -> None:
    assert settings(app_base_url=url).app_base_url == url
    with pytest.raises(ValueError, match="UMS_APP_BASE_URL"):
        remote_mail_settings(app_base_url=url)


@pytest.mark.parametrize("given", ["smtp_username", "smtp_password"])
def test_mail_credentials_come_in_pairs(given: str) -> None:
    with pytest.raises(ValueError, match="UMS_SMTP_USERNAME"):
        settings(**{given: secrets.token_urlsafe(16)})


async def test_a_non_ascii_domain_is_sent_as_punycode() -> None:
    message = Email(to="ann@ex\u00e4mple.com", subject="Hello", body="Body text\n")
    await SmtpEmailSender("localhost", 1025, "no-reply@example.com").send(message)
    [sent] = FakeSMTP.instances[0].sent
    assert sent["To"] == "ann@xn--exmple-cua.com"
