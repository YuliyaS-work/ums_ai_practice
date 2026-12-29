"""The only module that imports `smtplib`."""

import asyncio
import smtplib
import ssl
from email.message import EmailMessage

from app.services.ports.email_sender import Email, EmailDeliveryError


class SmtpEmailSender:
    def __init__(
        self,
        host: str,
        port: int,
        from_address: str,
        *,
        starttls: bool = False,
        username: str | None = None,
        password: str | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self._host, self._port, self._from = host, port, from_address
        self._starttls, self._username, self._password = starttls, username, password
        self._timeout = timeout_seconds

    async def send(self, email: Email) -> None:
        try:
            await asyncio.to_thread(self._send, email)
        except OSError as err:  # smtplib.SMTPException is a subclass
            raise EmailDeliveryError(type(err).__name__) from None

    def _send(self, email: Email) -> None:
        message = EmailMessage()
        message["From"] = self._from
        message["To"] = email.to
        message["Subject"] = email.subject
        message.set_content(email.body)
        with smtplib.SMTP(self._host, self._port, timeout=self._timeout) as server:
            if self._starttls:
                server.starttls(context=ssl.create_default_context())
            if self._username and self._password:
                server.login(self._username, self._password)
            server.send_message(message)
