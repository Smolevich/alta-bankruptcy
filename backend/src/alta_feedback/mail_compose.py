"""Composing a letter of the «Почта» section: recipients, {{variables}}, the HTML/text body and limits.

Everything here is pure; sending and storage are in `mail_send.py` and `mail_store.py`.
"""

import hashlib
import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from markupsafe import Markup

SUBJECT_MAX = 200
BODY_MAX = 20_000
RECIPIENTS_MAX = 80
NAME_MAX = 80

DEFAULT_SETTINGS: dict[str, int] = {
    # A mailing to the press list (57 addresses) fits in one hour; the global cap protects Resend.
    "per_user_hour": 80,
    "per_user_day": 80,
    "per_recipient_day": 1,
    "confirm_over": 5,
    # Resend's free plan stops at 100 a day; the margin is for tests and replies sent right before it.
    "global_day": 90,
}
NUMBER_SETTINGS = ("per_user_hour", "per_user_day", "per_recipient_day", "confirm_over", "global_day")
VARIABLES = {
    "name": "имя получателя, а если его нет — обращение по умолчанию на языке письма",
    "email": "адрес получателя",
}

# The letter's language sets its header, greeting and the same two-line signature as the group's
# letters to AOD: a letter to Serbs carries no Russian line. These are the code defaults: admins edit
# them as versions of the template (`mail_template.py`), and version 1 starts from them.
SIGNATURE_LANGS = {"sr": "по-сербски", "ru": "по-русски", "en": "по-английски"}
DEFAULT_SIGNATURE_LANG = "sr"
# Drafts made before the choice existed went out with the Russian signature.
LEGACY_SIGNATURE_LANG = "ru"
SIGNATURE_TEXTS = {
    "sr": {
        "name": "Група поверилаца ALTA BANKE A.D. BEOGRAD – U STEČAJU",
        "about": "Група поверилаца која међусобно сарађује у вези са питањима стечајног поступка ALTA банке.",
        "header": "ALTA — štediše",
        # Serbian puts names in the vocative, which a template cannot do: this greeting keeps the name as is.
        "greeting_named": "Dobar dan, {name},",
        "greeting_anonymous": "Poštovani,",
        "name_default": "deponente",
        "closing": "S poštovanjem,",
        "channel": "Kanal",
        "group": "Grupa",
        "site": "Sajt",
        "link_channel": "https://t.me/altabank_closed",
        "link_group": "https://t.me/Altadef50k",
        "link_site": "https://alta.smolevich.com",
    },
    "ru": {
        "name": "Группа кредиторов ALTA BANKA A.D. BEOGRAD – U STEČAJU",
        "about": "Группа кредиторов, совместно работающих по вопросам процедуры банкротства ALTA банка.",
        "header": "ALTA — вкладчики",
        "greeting_named": "Здравствуйте, {name}!",
        "greeting_anonymous": "Здравствуйте, {name}!",
        "name_default": "уважаемый вкладчик",
        "closing": "С уважением,",
        "channel": "Канал",
        "group": "Группа",
        "site": "Сайт",
        "link_channel": "https://t.me/altabank_closed",
        "link_group": "https://t.me/Altadef50k",
        "link_site": "https://alta.smolevich.com",
    },
    "en": {
        "name": "Group of creditors of ALTA BANKA A.D. BEOGRAD – U STEČAJU",
        "about": "A group of creditors cooperating on matters of the ALTA Bank bankruptcy proceedings.",
        "header": "ALTA — depositors",
        "greeting_named": "Dear {name},",
        "greeting_anonymous": "Dear depositor,",
        "name_default": "depositor",
        "closing": "Kind regards,",
        "channel": "Channel",
        "group": "Group",
        "site": "Website",
        "link_channel": "https://t.me/altabank_closed",
        "link_group": "https://t.me/Altadef50k",
        "link_site": "https://alta.smolevich.com",
    },
}

EMAIL = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
NAMED = re.compile(r"\s*(?P<name>[^<>]*?)\s*<(?P<email>[^<>]+)>\s*")
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_]+)\s*\}\}")
URL = re.compile(r"https://[^\s<>\"']+[^\s<>\"'.,;:!?)]")
# A text that opens with its own salutation gets no greeting from the template, or the reader sees two.
OWN_GREETING = re.compile(
    r"\A\s*("
    r"здравствуй\w*|добр\w+\s+(день|дня|вечер|утро)|привет(ствую|ствуем)?|уважаем\w*|дорог(ой|ая|ие)"
    r"|poštovan\w*|postovan\w*|uvažen\w*|uvazen\w*|drag[aie]|dobar\s+dan|dobro\s+(jutro|veče|vece)"
    r"|zdravo|pozdrav|pozdravljam\w*\s+(vas|sve)|поштован\w*|уважен\w*|драг[аие]|добар\s+дан"
    r"|добро\s+(јутро|вече)|здраво"
    r"|dear|hello|hey|hi|greetings|good\s+(morning|afternoon|evening|day)"
    r")\b(?!-)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Recipient:
    email: str
    name: str = ""


def parse_recipients(raw: str) -> tuple[list[Recipient], list[str]]:
    """One address per line, or separated by commas/semicolons; «Имя <адрес>» sets {{name}}."""
    found: dict[str, Recipient] = {}
    errors: list[str] = []
    for chunk in re.split(r"[\n,;]+", raw):
        if not chunk.strip():
            continue
        named = NAMED.fullmatch(chunk)
        name, email = (named["name"], named["email"].strip()) if named else ("", chunk.strip())
        if not EMAIL.fullmatch(email):
            errors.append(f"Не похоже на адрес: {chunk.strip()[:80]}")
            continue
        found.setdefault(email.lower(), Recipient(email.lower(), name.strip().strip('"')[:NAME_MAX]))
    if not found and not errors:
        errors.append("Укажите хотя бы один адрес.")
    if len(found) > RECIPIENTS_MAX:
        errors.append(f"Не больше {RECIPIENTS_MAX} адресов в одном письме.")
    return list(found.values()), errors


def unknown_variables(*texts: str) -> list[str]:
    names = {match for text in texts for match in PLACEHOLDER.findall(text)}
    return sorted(names - VARIABLES.keys())


def fill(text: str, values: dict[str, str]) -> str:
    return PLACEHOLDER.sub(lambda match: values.get(match[1], match[0]), text)


def values_for(recipient: Recipient, sign: "Signature") -> dict[str, str]:
    return {"name": recipient.name or sign.name_default, "email": recipient.email}


def body_html(text: str) -> Markup:
    """Plain text to email paragraphs: blank line — new paragraph, line break kept, https links clickable."""
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text.replace("\r\n", "\n")) if part.strip()]
    styled = '<p style="margin:0 0 16px 0;">{}</p>'
    link = '<a href="{0}" style="color:#9b2c22;text-decoration:underline;">{0}</a>'
    out = []
    for paragraph in paragraphs:
        escaped = html.escape(paragraph, quote=True)
        linked = URL.sub(lambda match: link.format(match[0]), escaped)
        out.append(styled.format(linked.replace("\n", "<br>")))
    return Markup("".join(out))


@dataclass(frozen=True)
class Signature:
    """The closing block and footer link labels of a letter in one language."""

    lang: str
    header: str
    greeting_named: str
    greeting_anonymous: str
    name_default: str
    name: str
    about: str
    closing: str
    channel: str
    group: str
    site: str
    link_channel: str
    link_group: str
    link_site: str


def signature_lang(raw: str | None) -> str:
    return raw if raw in SIGNATURE_LANGS else DEFAULT_SIGNATURE_LANG


def signature_for(lang: str, template: dict | None = None) -> Signature:
    """`template` is the current version from the store; without it, the code defaults."""
    code = signature_lang(lang)
    stored = (template or {}).get(code) or {}
    texts = SIGNATURE_TEXTS[code]
    return Signature(code, **{key: str(stored.get(key) or default) for key, default in texts.items()})


@dataclass(frozen=True)
class Letter:
    """`greeting` is the line the template puts above the text; empty when the letter has none."""

    subject: str
    greeting: str
    body_text: str
    body_html: Markup
    recipient: Recipient


def starts_with_greeting(body: str) -> bool:
    return OWN_GREETING.match(body) is not None


def adds_greeting(body: str, no_greeting: bool) -> bool:
    return not no_greeting and not starts_with_greeting(body)


def greeting_line(recipient: Recipient, sign: Signature) -> str:
    # replace, not str.format: an admin-edited greeting may hold any other braces.
    if recipient.name:
        return sign.greeting_named.replace("{name}", recipient.name)
    return sign.greeting_anonymous.replace("{name}", sign.name_default)


def letter_for(
    subject: str, body: str, recipient: Recipient, sign: Signature, no_greeting: bool = False
) -> Letter:
    values = values_for(recipient, sign)
    text = fill(body, values)
    greeting = greeting_line(recipient, sign) if adds_greeting(body, no_greeting) else ""
    return Letter(fill(subject, values), greeting, text, body_html(text), recipient)


def draft_errors(subject: str, body: str) -> list[str]:
    errors = []
    if not subject.strip():
        errors.append("Нужна тема письма.")
    if len(subject) > SUBJECT_MAX:
        errors.append(f"Тема длиннее {SUBJECT_MAX} знаков.")
    if not body.strip():
        errors.append("Нужен текст письма.")
    if len(body) > BODY_MAX:
        errors.append(f"Текст длиннее {BODY_MAX} знаков.")
    if unknown := unknown_variables(subject, body):
        names = ", ".join("{{" + name + "}}" for name in unknown)
        errors.append(f"Неизвестные переменные: {names}. Доступны: {{{{name}}}}, {{{{email}}}}.")
    return errors


def content_hash(subject: str, body: str) -> str:
    """Same subject and text after trimming — the same letter, whatever the recipient."""
    normal = f"{subject.strip()}\n{re.sub(r'\s+', ' ', body).strip()}"
    return hashlib.sha256(normal.encode()).hexdigest()


TEST_VALID = timedelta(hours=24)


def draft_version(
    subject: str,
    body: str,
    template_source: str,
    sign: Signature,
    files: tuple[str, ...] = (),
    no_greeting: bool = False,
) -> str:
    """Everything that shapes the letter apart from the recipient: a change to any of it needs a new test.

    `files` are the attachments' names and hashes, so a swapped file needs a new test too; `sign` is the
    template of the letter's language, so a test signed in one language does not clear a mailing signed
    in another, and an edited template needs a new test.
    """
    parts = [
        subject,
        body,
        template_source,
        ",".join(sorted(VARIABLES)),
        *files,
        *(f"{key}={value}" for key, value in vars(sign).items()),
        f"no_greeting={no_greeting}",
    ]
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def is_mass(recipient_count: int, test: bool) -> bool:
    """Anything to more than one address that is not a test to self, a reply included."""
    return not test and recipient_count > 1


def is_test_fresh(tested_at: datetime | None, now: datetime) -> bool:
    return tested_at is not None and now - tested_at <= TEST_VALID


def self_test_passed(tested_at: datetime | None, approved_at: datetime | None, now: datetime) -> bool:
    """A fresh test of this version reached the author and they confirmed it after the latest one."""
    return is_test_fresh(tested_at, now) and approved_at is not None and approved_at >= tested_at


def confirmation_ok(typed: str, count: int) -> bool:
    """The author types how many letters will go out; a wrong number means they did not read the screen."""
    return typed.strip().isdigit() and int(typed.strip()) == count


@dataclass(frozen=True)
class Headroom:
    """How many more letters may go out today: for the author and for the whole service."""

    author_day: int
    global_day: int


@dataclass(frozen=True)
class Usage:
    """What was already sent, from the store: per author, per recipient, the whole service today."""

    author_hour: int
    author_day: int
    global_day: int
    recipient_day: dict[str, int] = field(default_factory=dict)
    duplicates: frozenset[str] = frozenset()
    thread_recipients: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Verdict:
    """Who gets the letter and why the rest do not; `blocked` stops the whole send."""

    allowed: list[Recipient]
    skipped: dict[str, str]
    blocked: list[str]
    needs_confirm: bool
    over_global: bool


def check_limits(
    recipients: list[Recipient],
    usage: Usage,
    settings: dict,
    may_send_many: bool,
    test: bool = False,
) -> Verdict:
    """`may_send_many`: the author's role allows mailings (owner or «может рассылать»)."""
    skipped: dict[str, str] = {}
    allowed: list[Recipient] = []
    for recipient in recipients:
        if test:
            allowed.append(recipient)
        elif recipient.email in usage.duplicates:
            skipped[recipient.email] = "это же письмо уже уходило этому адресату"
        elif recipient.email not in usage.thread_recipients and usage.recipient_day.get(
            recipient.email, 0
        ) >= int(settings["per_recipient_day"]):
            skipped[recipient.email] = "этому адресату сегодня уже писали"
        else:
            allowed.append(recipient)
    count = len(allowed)
    blocked = []
    large = not test and len(recipients) > int(settings["confirm_over"])
    if large and not may_send_many:
        blocked.append(
            f"Больше {settings['confirm_over']} адресатов в одном письме может отправить только тот, "
            "кому разрешены рассылки."
        )
    if usage.author_hour + count > int(settings["per_user_hour"]):
        blocked.append(f"Лимит {settings['per_user_hour']} писем в час на человека: уже {usage.author_hour}.")
    if usage.author_day + count > int(settings["per_user_day"]):
        blocked.append(f"Лимит {settings['per_user_day']} писем в сутки на человека: уже {usage.author_day}.")
    over_global = usage.global_day + count > int(settings["global_day"])
    if over_global:
        blocked.append(
            f"Общий дневной лимит {settings['global_day']} писем: сегодня уже {usage.global_day}. "
            "Отправка остановлена, Стасу ушло уведомление."
        )
    if not allowed and not blocked:
        blocked.append("Некому отправлять: все адресаты отсеяны правилами ниже.")
    return Verdict(allowed, skipped, blocked, not test and len(recipients) > 1, over_global)


def headroom(usage: Usage, settings: dict) -> Headroom:
    return Headroom(
        max(0, int(settings["per_user_day"]) - usage.author_day),
        max(0, int(settings["global_day"]) - usage.global_day),
    )


def parse_settings(form: dict[str, str], current: dict) -> tuple[dict, list[str]]:
    """Settings page form: numbers from 0 to 1000. The letter's texts are in `mail_template.py`."""
    updated, errors = dict(current), []
    for key in NUMBER_SETTINGS:
        value = form.get(key, "").strip()
        if not value.isdigit() or int(value) > 1000:
            errors.append(f"«{key}» — целое число от 0 до 1000.")
        else:
            updated[key] = int(value)
    return updated, errors
