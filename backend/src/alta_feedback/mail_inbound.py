"""Incoming mail for contact@: the Cloudflare Email Worker posts the raw letter here, signed.

Pure parts: the signature check and turning a raw RFC 822 message into what the inbox shows.
"""

import hashlib
import hmac
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import getaddresses, parseaddr

RAW_MAX = 25 * 1024 * 1024
SIGNATURE_MAX_AGE = timedelta(minutes=5)
TEXT_MAX = 200_000
HTML_MAX = 1_000_000
FILENAME_MAX = 120
SIGNATURE_HEADER = "x-alta-signature"
TIMESTAMP_HEADER = "x-alta-timestamp"


def inbound_secret_from_env(env: Mapping[str, str] = os.environ) -> str:
    return env.get("MAIL_INBOUND_SECRET", "").strip()


def signature(secret: str, timestamp: str, raw: bytes) -> str:
    """HMAC-SHA256 over «timestamp.» + raw body, hex; the Worker computes the same."""
    return hmac.new(secret.encode(), timestamp.encode() + b"." + raw, hashlib.sha256).hexdigest()


def signature_ok(secret: str, timestamp: str, raw: bytes, given: str, now: datetime) -> bool:
    if not secret or not given or not timestamp.isdigit():
        return False
    if abs(now.timestamp() - int(timestamp)) > SIGNATURE_MAX_AGE.total_seconds():
        return False
    return hmac.compare_digest(signature(secret, timestamp, raw), given)


@dataclass(frozen=True)
class Attachment:
    name: str
    content_type: str
    data: bytes


@dataclass(frozen=True)
class Incoming:
    message_id: str
    from_addr: str
    from_name: str
    to_addr: str
    subject: str
    sent_at: str
    in_reply_to: str
    references: str
    text: str
    html: str
    attachments: list[Attachment] = field(default_factory=list)


def safe_filename(name: str | None, index: int) -> str:
    clean = re.sub(r"[^\w.\- ()\[\]]+", "_", name or "", flags=re.UNICODE).strip(" ._")
    return clean[:FILENAME_MAX] or f"attachment-{index}"


def body_of(message: EmailMessage, kind: str) -> str:
    part = message.get_body(preferencelist=(kind,))
    if part is None:
        return ""
    try:
        return str(part.get_content())
    except (LookupError, ValueError):
        payload = part.get_payload(decode=True) or b""
        return payload.decode("utf-8", errors="replace")


def attachments_of(message: EmailMessage) -> list[Attachment]:
    found = []
    for index, part in enumerate(message.iter_attachments(), start=1):
        data = part.get_payload(decode=True)
        if isinstance(data, bytes):
            found.append(Attachment(safe_filename(part.get_filename(), index), part.get_content_type(), data))
    return found


def header(message: EmailMessage, name: str, limit: int = 1000) -> str:
    return str(message.get(name, "") or "").strip()[:limit]


def parse_message(raw: bytes, envelope_to: str = "") -> Incoming:
    message = BytesParser(policy=policy.default).parsebytes(raw)
    name, address = parseaddr(header(message, "Reply-To") or header(message, "From"))
    if not address:
        name, address = parseaddr(header(message, "From"))
    to = envelope_to or ", ".join(addr for _, addr in getaddresses([header(message, "To")]) if addr)
    message_id = header(message, "Message-ID", 500)
    return Incoming(
        message_id=message_id or "<no-id-" + hashlib.sha256(raw).hexdigest()[:32] + ">",
        from_addr=address.lower()[:320],
        from_name=name[:200],
        to_addr=to[:500],
        subject=header(message, "Subject", 500),
        sent_at=header(message, "Date", 100),
        in_reply_to=header(message, "In-Reply-To", 500),
        references=header(message, "References", 4000),
        text=body_of(message, "plain")[:TEXT_MAX],
        html=body_of(message, "html")[:HTML_MAX],
        attachments=attachments_of(message),
    )


def reply_subject(subject: str) -> str:
    return subject if re.match(r"(?i)^\s*(re|ответ)\s*:", subject) else f"Re: {subject}".strip()


def quoted(text: str, who: str, when: str) -> str:
    """The original under the reply, «> » per line, as mail clients do."""
    lines = "\n".join(f"> {line}" for line in text.strip().splitlines()[:200])
    return f"\n\n{when}, {who}:\n{lines}" if lines else ""


def reply_headers(incoming: Mapping) -> dict[str, str]:
    """In-Reply-To and References so the reply lands in the sender's own thread."""
    message_id = str(incoming.get("message_id") or "")
    if not message_id or message_id.startswith("<no-id-"):
        return {}
    references = " ".join(part for part in (str(incoming.get("references") or ""), message_id) if part)
    return {"In-Reply-To": message_id, "References": references[-4000:]}
