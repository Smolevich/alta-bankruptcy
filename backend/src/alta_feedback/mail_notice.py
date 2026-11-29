"""Telegram notices about mass mail of the «Почта» section: who gets them and what they say.

Pure; the bot call is `mail_send.TelegramNotifier`.
"""

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from alta_feedback.mail_auth import SENDER, can

BELGRADE = ZoneInfo("Europe/Belgrade")
# A send this large takes a while; the group hears about it when it starts, not only at the end.
START_NOTICE_FROM = 50


@dataclass(frozen=True)
class Run:
    subject: str
    total: int
    initiator: str
    at: datetime
    link: str


def addresses(count: int) -> str:
    """1 адрес, 2 адреса, 5 адресов, 21 адрес."""
    tens, ones = count % 100, count % 10
    if ones == 1 and tens != 11:
        word = "адрес"
    elif 2 <= ones <= 4 and not 12 <= tens <= 14:
        word = "адреса"
    else:
        word = "адресов"
    return f"{count} {word}"


def belgrade_time(moment: datetime) -> str:
    return moment.astimezone(BELGRADE).strftime("%d.%m.%Y %H:%M") + " (Белград)"


def person(user: dict) -> str:
    """«Имя @username», whichever parts Telegram gave."""
    handle = f"@{user['username']}" if user.get("username") else ""
    return " ".join(part for part in (user.get("name") or "", handle) if part) or str(user["tg_id"])


def finished_text(run: Run, delivered: int, failed: int) -> str:
    return (
        f"📨 Рассылка «{run.subject}» — {addresses(run.total)} (ушло {delivered}, ошибок {failed}), "
        f"запустил(а) {run.initiator}, {belgrade_time(run.at)}. Журнал: {run.link}"
    )


def started_text(run: Run) -> str:
    return (
        f"📨 Началась рассылка «{run.subject}» — {addresses(run.total)}, запустил(а) {run.initiator}, "
        f"{belgrade_time(run.at)}. Итог придёт отдельным сообщением. Журнал: {run.link}"
    )


def dry_run_text(run: Run) -> str:
    return (
        f"🧪 Пробный прогон рассылки «{run.subject}» — {addresses(run.total)}, письма не отправлялись. "
        f"Запустил(а) {run.initiator}, {belgrade_time(run.at)}. Журнал: {run.link}"
    )


def notice_chats(owner_id: int, users: list[dict]) -> list[int]:
    """The owner and every active user who may send mass mail, each once."""
    chats = [owner_id] if owner_id else []
    for user in users:
        if user["active"] and can(user["role"], SENDER) and user["tg_id"] not in chats:
            chats.append(user["tg_id"])
    return chats
