"""Network edges of the «Почта» section: Resend for email, the bot for a notice to the owner."""

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

RESEND_URL = "https://api.resend.com/emails"
DEFAULT_FROM = "contact@alta.smolevich.com"


@dataclass(frozen=True)
class Outgoing:
    sender_name: str
    to: str
    subject: str
    html: str
    text: str
    idempotency_key: str
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class SendResult:
    ok: bool
    provider_id: str = ""
    error: str = ""


type Sender = Callable[[Outgoing], SendResult]
type Notifier = Callable[[str], None]


def from_address(name: str, address: str) -> str:
    """«Name <address>» with the name quoted, so a comma or a dot in it does not split the header."""
    clean = name.replace('"', "").replace("\\", "").strip()
    return f'"{clean}" <{address}>' if clean else address


class ResendSender:
    def __init__(self, api_key: str, address: str = DEFAULT_FROM, timeout: float = 15.0) -> None:
        self.api_key = api_key
        self.address = address
        self.timeout = timeout

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def __call__(self, mail: Outgoing) -> SendResult:
        if not self.api_key:
            return SendResult(False, error="отправка не настроена")
        body = json.dumps(
            {
                "from": from_address(mail.sender_name, self.address),
                "to": [mail.to],
                "reply_to": self.address,
                "subject": mail.subject,
                "html": mail.html,
                "text": mail.text,
                **({"headers": mail.headers} if mail.headers else {}),
            }
        ).encode()
        request = urllib.request.Request(
            RESEND_URL,
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                # A retried request with the same key is not sent twice (Resend keeps keys for 24 hours).
                "Idempotency-Key": mail.idempotency_key,
                "User-Agent": "alta-mail/1",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return SendResult(True, provider_id=str(json.load(response).get("id", "")))
        except urllib.error.HTTPError as error:
            return SendResult(False, error=f"Resend {error.code}: {provider_message(error)}")
        except (urllib.error.URLError, TimeoutError, ValueError) as error:
            return SendResult(False, error=f"нет связи с Resend: {type(error).__name__}")


def provider_message(error: urllib.error.HTTPError) -> str:
    try:
        return str(json.load(error).get("message", ""))[:200]
    except ValueError:
        return ""


class TelegramNotifier:
    """A short message from the login bot to the owner; the owner must have started the bot once."""

    def __init__(self, bot_token: str, chat_id: int, timeout: float = 5.0) -> None:
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.timeout = timeout

    def __call__(self, text: str) -> None:
        if not self.bot_token or not self.chat_id:
            return
        data = urllib.parse.urlencode({"chat_id": self.chat_id, "text": text}).encode()
        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        try:
            urllib.request.urlopen(url, data=data, timeout=self.timeout).close()
        except (urllib.error.URLError, TimeoutError):
            pass


def resend_from_env(env: Mapping[str, str] = os.environ) -> ResendSender:
    return ResendSender(
        env.get("RESEND_API_KEY", "").strip(), env.get("MAIL_FROM", "").strip() or DEFAULT_FROM
    )
