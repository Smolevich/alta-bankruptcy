"""Sign-in to the «Почта» section: Telegram Login Widget, signed session cookie, CSRF and roles.

Only administrators of the working group get in (plain members do not: the section can write on
behalf of ALTA); the owner and a short list of exceptions (people who help but are not group admins)
are set by configuration and skip the group check. Every newcomer starts as a reader and the owner
raises them. Everything here is pure except `TelegramMembers`, the Bot API edge.
"""

import base64
import binascii
import hashlib
import hmac
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

# The widget redirects right after the person confirms; an older signature is a replayed link.
AUTH_MAX_AGE = timedelta(minutes=5)
SESSION_TTL = timedelta(hours=12)
# Admin status is re-checked this often while the person keeps working, so a removed or demoted admin
# loses access within minutes, not at the end of the session.
MEMBER_RECHECK = timedelta(minutes=10)
# When Telegram does not answer, a recent positive check is still trusted for this long.
MEMBER_GRACE = timedelta(hours=2)
COOKIE = "alta_mail"

OWNER, SENDER, REPLIER, READER = "owner", "sender", "replier", "reader"
ROLES = (OWNER, SENDER, REPLIER, READER)
# What each role may do; a higher role includes everything below it.
ROLE_LABELS = {
    OWNER: "владелец",
    SENDER: "может рассылать",
    REPLIER: "может отвечать",
    READER: "читатель",
}
EDITABLE_ROLES = (SENDER, REPLIER, READER)
ADMIN_STATUSES = frozenset({"creator", "administrator"})


@dataclass(frozen=True)
class TgUser:
    id: int
    name: str
    username: str


@dataclass(frozen=True)
class MailConfig:
    bot_token: str
    bot_username: str
    chat_id: str
    owner_id: int
    extra_ids: frozenset[int] = frozenset()

    @property
    def enabled(self) -> bool:
        return bool(self.bot_token and self.bot_username and self.chat_id and self.owner_id)

    def skips_group_check(self, user_id: int) -> bool:
        return user_id == self.owner_id or user_id in self.extra_ids


def parse_ids(raw: str) -> frozenset[int]:
    """Comma- or space-separated Telegram ids; anything that is not a number is dropped."""
    parts = raw.replace(",", " ").split()
    return frozenset(int(part) for part in parts if part.lstrip("-").isdigit())


def config_from_env(env: Mapping[str, str] = os.environ) -> MailConfig:
    owner = env.get("MAIL_OWNER_TG_ID", "").strip()
    return MailConfig(
        bot_token=env.get("MAIL_BOT_TOKEN", "").strip(),
        bot_username=env.get("MAIL_BOT_USERNAME", "").strip().lstrip("@"),
        chat_id=env.get("MAIL_WG_CHAT_ID", "").strip(),
        owner_id=int(owner) if owner.lstrip("-").isdigit() else 0,
        extra_ids=parse_ids(env.get("MAIL_EXTRA_TG_IDS", "")),
    )


class LoginError(Exception):
    """The widget data is not signed by our bot, is too old or was already used."""


def check_string(fields: Mapping[str, str]) -> str:
    return "\n".join(f"{key}={fields[key]}" for key in sorted(fields) if key != "hash")


def widget_hash(fields: Mapping[str, str], bot_token: str) -> str:
    """https://core.telegram.org/widgets/login#checking-authorization"""
    secret = hashlib.sha256(bot_token.encode()).digest()
    return hmac.new(secret, check_string(fields).encode(), hashlib.sha256).hexdigest()


def verify_login(fields: Mapping[str, str], bot_token: str, now: datetime) -> TgUser:
    given = fields.get("hash", "")
    if not bot_token or not given or not hmac.compare_digest(widget_hash(fields, bot_token), given):
        raise LoginError("bad_signature")
    auth_date = fields.get("auth_date", "")
    if not auth_date.isdigit() or now.timestamp() - int(auth_date) > AUTH_MAX_AGE.total_seconds():
        raise LoginError("expired")
    if not fields.get("id", "").isdigit():
        raise LoginError("bad_signature")
    name = " ".join(part for part in (fields.get("first_name"), fields.get("last_name")) if part)
    return TgUser(int(fields["id"]), name[:120], (fields.get("username") or "")[:64])


class UsedHashes:
    """Widget hashes already accepted: the same login link does not work twice."""

    def __init__(self) -> None:
        self.expires: dict[str, float] = {}

    def claim(self, value: str, now: datetime) -> bool:
        moment = now.timestamp()
        self.expires = {item: until for item, until in self.expires.items() if until > moment}
        if value in self.expires:
            return False
        self.expires[value] = moment + AUTH_MAX_AGE.total_seconds()
        return True


def session_key(bot_token: str) -> bytes:
    return hmac.new(bot_token.encode(), b"alta-mail/session/v1", hashlib.sha256).digest()


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(key: bytes, body: str) -> str:
    return b64(hmac.new(key, body.encode(), hashlib.sha256).digest())


@dataclass(frozen=True)
class Session:
    user_id: int
    sid: str
    expires: int


def make_session(user_id: int, sid: str, key: bytes, now: datetime) -> str:
    """Cookie value: the user, a random session id (revocable in the store) and the expiry, signed."""
    expires = int((now + SESSION_TTL).timestamp())
    body = b64(json.dumps({"u": user_id, "s": sid, "e": expires}).encode())
    return f"{body}.{sign(key, body)}"


def read_session(cookie: str | None, key: bytes, now: datetime) -> Session | None:
    if not cookie or cookie.count(".") != 1:
        return None
    body, signature = cookie.split(".")
    if not hmac.compare_digest(sign(key, body), signature):
        return None
    try:
        data = json.loads(unb64(body))
    except (binascii.Error, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("e"), int) or data["e"] < now.timestamp():
        return None
    return Session(int(data["u"]), str(data["s"]), data["e"])


def csrf_token(key: bytes, session: Session) -> str:
    """Bound to the session: a token from another session or after logout does not fit."""
    return sign(key, f"csrf:{session.sid}")


def csrf_ok(key: bytes, session: Session, given: str) -> bool:
    return bool(given) and hmac.compare_digest(csrf_token(key, session), given)


def same_origin(headers: Mapping[str, str], host: str) -> bool:
    """POST only from our own pages: the browser's Sec-Fetch-Site, else the Origin (or Referer) host.

    Under a no-referrer policy a browser sends `Origin: null` even on a same-origin form, so
    Sec-Fetch-Site, which it sends regardless of the policy, is read first.
    """
    fetch_site = headers.get("sec-fetch-site", "")
    if fetch_site:
        return fetch_site == "same-origin"
    source = headers.get("origin") or headers.get("referer") or ""
    return bool(source) and urllib.parse.urlsplit(source).netloc == host


def role_rank(role: str) -> int:
    return len(ROLES) - ROLES.index(role) if role in ROLES else 0


def can(role: str, needed: str) -> bool:
    return role_rank(role) >= role_rank(needed)


def membership_state(
    trusted: bool, checked_at: datetime | None, ok_at: datetime | None, now: datetime
) -> str:
    """'ok' — let in, 'check' — ask Telegram now, then decide. `trusted` skips the group check."""
    if trusted:
        return "ok"
    if checked_at is not None and now - checked_at < MEMBER_RECHECK and ok_at == checked_at:
        return "ok"
    return "check"


def still_trusted(ok_at: datetime | None, now: datetime) -> bool:
    """Telegram is down: keep a member in only if their last positive check is recent."""
    return ok_at is not None and now - ok_at < MEMBER_GRACE


def is_admin(answer: Mapping) -> bool:
    """getChatMember result: only the group's creator and administrators may sign in."""
    return answer.get("status") in ADMIN_STATUSES


type MemberCheck = Callable[[int], bool | None]


class TelegramMembers:
    """Bot API getChatMember: is the user an admin of the group; None when Telegram did not answer."""

    def __init__(self, config: MailConfig, timeout: float = 5.0) -> None:
        self.config = config
        self.timeout = timeout

    def __call__(self, user_id: int) -> bool | None:
        query = urllib.parse.urlencode({"chat_id": self.config.chat_id, "user_id": user_id})
        url = f"https://api.telegram.org/bot{self.config.bot_token}/getChatMember?{query}"
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as response:
                data = json.load(response)
        except urllib.error.HTTPError as error:
            # 400 "user not found" / "member not found" is a definite no; anything else is unknown.
            return False if error.code == 400 else None
        except (urllib.error.URLError, TimeoutError, ValueError):
            return None
        return is_admin(data.get("result") or {}) if data.get("ok") else None
