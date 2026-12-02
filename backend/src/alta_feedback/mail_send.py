"""Network edges of the «Почта» section: Resend for email, the bot for a notice to the owner."""

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from alta_feedback.mail_files import Attachment

RESEND_URL = "https://api.resend.com/emails"
RETRY_WAIT_MAX = 5.0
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
    attachments: tuple[Attachment, ...] = ()


@dataclass(frozen=True)
class SendResult:
    ok: bool
    provider_id: str = ""
    error: str = ""


DELIVERED, BLOCKED, FAILED = "delivered", "blocked", "failed"

type Sender = Callable[[Outgoing], SendResult]
# (chat id, text) → DELIVERED | BLOCKED | FAILED
type Notifier = Callable[[int, str], str]


def from_address(name: str, address: str) -> str:
    """«Name <address>» with the name quoted, so a comma or a dot in it does not split the header."""
    clean = name.replace('"', "").replace("\\", "").strip()
    return f'"{clean}" <{address}>' if clean else address


class ResendSender:
    def __init__(self, api_key: str, address: str = DEFAULT_FROM, timeout: float = 30.0) -> None:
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
                **({"attachments": resend_attachments(mail.attachments)} if mail.attachments else {}),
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
        result = SendResult(False, error="Resend 429")
        for attempt in range(2):
            try:
                return self.post(request)
            except urllib.error.HTTPError as error:
                result = SendResult(False, error=f"Resend {error.code}: {provider_message(error)}")
                if error.code != 429 or attempt:
                    return result
                # Over the per-second rate a mass send waits once; the Idempotency-Key keeps it from doubling.
                time.sleep(retry_wait(error.headers.get("retry-after", "")))
            except (urllib.error.URLError, TimeoutError, ValueError) as error:
                return SendResult(False, error=f"нет связи с Resend: {type(error).__name__}")
        return result

    def post(self, request: urllib.request.Request) -> SendResult:
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return SendResult(True, provider_id=str(json.load(response).get("id", "")))


def resend_attachments(files: tuple[Attachment, ...]) -> list[dict[str, str]]:
    return [
        {
            "filename": item.name,
            "content": base64.b64encode(item.data).decode(),
            "content_type": item.content_type,
        }
        for item in files
    ]


def retry_wait(raw: str) -> float:
    try:
        return min(max(float(raw), 0.0), RETRY_WAIT_MAX)
    except ValueError:
        return 1.0


def provider_message(error: urllib.error.HTTPError) -> str:
    try:
        return str(json.load(error).get("message", ""))[:200]
    except ValueError:
        return ""


class TelegramNotifier:
    """A short message from the login bot to one person; they must have pressed Start in the bot once."""

    def __init__(self, bot_token: str, timeout: float = 5.0) -> None:
        self.bot_token = bot_token
        self.timeout = timeout

    def __call__(self, chat_id: int, text: str) -> str:
        if not self.bot_token or not chat_id:
            return FAILED
        data = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode()
        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        try:
            urllib.request.urlopen(url, data=data, timeout=self.timeout).close()
        except urllib.error.HTTPError as error:
            # 403: the person never pressed Start or blocked the bot; the bot cannot write first.
            return BLOCKED if error.code == 403 else FAILED
        except (urllib.error.URLError, TimeoutError):
            return FAILED
        return DELIVERED


def resend_from_env(env: Mapping[str, str] = os.environ) -> ResendSender:
    return ResendSender(
        env.get("RESEND_API_KEY", "").strip(), env.get("MAIL_FROM", "").strip() or DEFAULT_FROM
    )
