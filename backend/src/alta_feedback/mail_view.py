"""What the «Почта» pages show: journal lines and mailings in plain words, built from stored rows."""

from dataclasses import dataclass, field, replace
from datetime import datetime

from alta_feedback.mail_auth import ROLE_LABELS
from alta_feedback.mail_notice import BELGRADE, addresses
from alta_feedback.mail_store import parse_time

MONTHS = ("янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")
# Journal filters: query value → caption and the kinds of line it keeps.
KINDS = {
    "": ("Всё", None),
    "tests": ("Тесты себе", {"test"}),
    "mail": ("Письма и рассылки", {"mail", "mass"}),
    "inbox": ("Входящие", {"inbox"}),
    "access": ("Входы и роли", {"access", "settings"}),
}

# Why a sign-in was refused, for the owner reading the journal; the codes are `mail_web.login` reasons.
LOGIN_FAILURES = {
    "not_member": "не администратор группы",
    "unavailable": "Telegram не ответил",
    "expired": "ссылка входа устарела",
    "replayed": "ссылка входа уже использована",
}


def when(raw: str | datetime | None) -> str:
    """«29 ноя, 19:06» by Belgrade time, the zone the bot's notices use too."""
    moment = raw if isinstance(raw, datetime) else parse_time(raw)
    if moment is None:
        return ""
    local = moment.astimezone(BELGRADE)
    return f"{local.day} {MONTHS[local.month - 1]}, {local:%H:%M}"


@dataclass(frozen=True)
class Delivery:
    recipient: str
    ok: bool
    error: str = ""
    attachments: tuple[str, ...] = ()


@dataclass(frozen=True)
class Line:
    at: str
    kind: str
    who: str
    what: str
    to: str = ""
    result: str = ""
    ok: bool | None = None
    link: str = ""
    deliveries: tuple[Delivery, ...] = ()


def deliveries_of(rows: list[dict]) -> tuple[Delivery, ...]:
    return tuple(Delivery(row["recipient"], bool(row["ok"]), row.get("error") or "") for row in rows)


def outcome(rows: tuple[Delivery, ...], planned: int | None = None) -> tuple[str, bool | None]:
    """«дошло», «ушло 5 из 6» and whether everything went; nothing recorded yet means unknown."""
    if not rows:
        return ("писем не отправлено", None) if planned == 0 else ("", None)
    good = sum(item.ok for item in rows)
    if len(rows) == 1:
        return ("ушло", True) if good else (f"не ушло: {rows[0].error or 'ошибка'}", False)
    return f"ушло {good} из {len(rows)}", good == len(rows)


def subject_of(detail: dict) -> str:
    return f"«{detail['subject']}»" if detail.get("subject") else ""


def recipients_text(rows: tuple[Delivery, ...], fallback: str = "") -> str:
    if len(rows) == 1:
        return rows[0].recipient
    if rows:
        return addresses(len(rows))
    return fallback


def mail_line(entry: dict, base: Line, sent: dict[int, list[dict]]) -> Line:
    detail, action = entry["detail"], entry["action"]
    draft = detail.get("draft") if isinstance(detail.get("draft"), int) else None
    rows = deliveries_of(sent.get(draft, [])) if draft is not None else ()
    if action == "test":
        result, ok = outcome(rows)
        if not rows and "sent" in detail:
            result, ok = ("ушло", True) if detail["sent"] else ("не ушло", False)
        return replace(base, kind="test", what=f"тест себе {subject_of(detail)}".strip(),
                       to=detail.get("to") or recipients_text(rows), result=result, ok=ok,
                       link=f"/pochta/drafts/{detail.get('of_draft') or draft}" if draft else "",
                       deliveries=rows)
    if action == "send":
        result, ok = outcome(rows)
        return replace(base, kind="mail", what=f"отправил письмо {subject_of(detail)}".strip(),
                       to=recipients_text(rows), result=result, ok=ok,
                       link=f"/pochta/drafts/{draft}" if draft else "", deliveries=rows)
    planned = detail.get("of")
    to = addresses(planned) if isinstance(planned, int) else ""
    link = f"/pochta/journal/{entry['id']}"
    if action == "dry_run":
        return replace(base, kind="mass", what=f"пробный прогон рассылки {subject_of(detail)}".strip(),
                       to=to, result="письма не отправлялись", link=link)
    if "sent" in detail:
        failed = detail.get("failed", 0)
        result = f"ушло {detail['sent']} из {planned}" + (f", ошибок {failed}" if failed else "")
        ok = not failed
    else:
        result, ok = "отправляется", None
    return replace(base, kind="mass", what=f"рассылка {subject_of(detail)}".strip(),
                   to=to, result=result, ok=ok, link=link, deliveries=rows)


def other_line(entry: dict, base: Line, names: dict[int, str]) -> Line:
    detail, action = entry["detail"], entry["action"]
    match action:
        case "login":
            return replace(base, kind="access", what="вход")
        case "logout":
            return replace(base, kind="access", what="выход")
        case "login_failed":
            reason = LOGIN_FAILURES.get(detail.get("reason", ""), detail.get("reason", ""))
            telegram = detail.get("telegram", "")
            return replace(base, kind="access", what="вход не удался",
                           result=f"{reason} ({telegram})" if telegram else reason, ok=False)
        case "member_lost":
            return replace(base, kind="access", what="больше не администратор группы",
                           result="доступ закрыт", ok=False)
        case "role":
            target = names.get(detail.get("user"), str(detail.get("user", "")))
            role = ROLE_LABELS.get(detail.get("role", ""), detail.get("role", ""))
            return replace(base, kind="access", what=f"смена роли: {target}", result=role)
        case "settings":
            return replace(base, kind="settings", what="изменил настройки раздела")
        case "template":
            lang = str(detail.get("lang", "")).upper()
            return replace(base, kind="settings", what=f"изменил шаблон письма {lang}".strip(),
                           result=f"версия {detail.get('version', '?')}", link="/pochta/template")
        case "template_restore":
            restored = detail.get("restored_from", "?")
            return replace(base, kind="settings", what=f"вернул версию {restored} шаблона",
                           result=f"версия {detail.get('version', '?')}", link="/pochta/template")
        case "limit_hit":
            return replace(base, kind="mail", what="упёрся в общий дневной лимит",
                           result=f"хотел отправить {detail.get('wanted', '?')}", ok=False)
        case "test_email":
            sent = detail.get("sent")
            return replace(base, kind="test", what="указал адрес для тестов",
                           to=detail.get("to", ""),
                           result="ушло письмо со ссылкой" if sent else "письмо со ссылкой не ушло",
                           ok=bool(sent))
        case "test_ok":
            return replace(base, kind="test", what=f"проверил тест {subject_of(detail)}".strip(),
                           result="вёрстка в порядке", ok=True,
                           link=f"/pochta/drafts/{detail['draft']}" if detail.get("draft") else "")
        case "test_email_confirmed":
            return replace(base, kind="test", what="подтвердил адрес для тестов",
                           to=detail.get("to", ""), result="адрес работает", ok=True)
    return replace(base, kind="access", what=action)


def audit_line(entry: dict, sent: dict[int, list[dict]], names: dict[int, str]) -> Line:
    base = Line(entry["at"], "", entry.get("name") or entry.get("username") or str(entry["tg_id"]), "")
    if entry["action"] in ("test", "send", "mass_send", "dry_run"):
        return mail_line(entry, base, sent)
    return other_line(entry, base, names)


def inbox_line(item: dict) -> Line:
    answered = item["status"] == "answered"
    return Line(
        item["received_at"], "inbox", item.get("from_name") or item["from_addr"],
        f"пришло письмо «{item['subject'] or 'без темы'}»", "",
        "отвечено" if answered else "новое", True if answered else None, f"/pochta/inbox/{item['id']}",
    )


def journal_lines(
    entries: list[dict], inbox: list[dict], sent: dict[int, list[dict]], names: dict[int, str],
    kind: str = "",
) -> list[Line]:
    """Section actions and incoming letters in one feed, newest first, optionally of one kind."""
    lines = [audit_line(entry, sent, names) for entry in entries] + [inbox_line(item) for item in inbox]
    keep = KINDS.get(kind, KINDS[""])[1]
    chosen = [line for line in lines if keep is None or line.kind in keep]
    return sorted(chosen, key=lambda line: parse_time(line.at) or datetime.min.replace(tzinfo=BELGRADE),
                  reverse=True)


def drafts_in(entries: list[dict]) -> list[int]:
    found = {entry["detail"].get("draft") for entry in entries}
    return sorted(draft for draft in found if isinstance(draft, int))


@dataclass
class Mailing:
    draft_id: int
    subject: str
    author: str
    at: str
    test: bool
    signature_lang: str = "ru"
    deliveries: list[Delivery] = field(default_factory=list)

    @property
    def good(self) -> int:
        return sum(item.ok for item in self.deliveries)

    @property
    def failed(self) -> int:
        return len(self.deliveries) - self.good


def mailings(rows: list[dict]) -> list[Mailing]:
    """Per-recipient sent rows grouped into one item per letter or mailing, newest first."""
    found: dict[int, Mailing] = {}
    for row in rows:
        author = row.get("name") or str(row["tg_id"])
        item = found.setdefault(
            row["draft_id"], Mailing(
                row["draft_id"], row["subject"], author, row["at"], bool(row["test"]),
                row.get("signature_lang") or "ru",
            ),
        )
        item.deliveries.append(
            Delivery(
                row["recipient"], bool(row["ok"]), row.get("error") or "", tuple(row.get("attachments") or ())
            )
        )
        item.at = max(item.at, row["at"])
    return sorted(found.values(), key=lambda item: item.at, reverse=True)
