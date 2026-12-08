"""The editable letter template of the «Почта» section: its fields, the form rules and what changed.

A template is `{lang: {field: text}}` for every letter language; every save stores a whole new version
(`mail_store.MailStore.add_template_version`), so any earlier one can be brought back. Pure functions only.
"""

from dataclasses import dataclass

from alta_feedback.mail_compose import SIGNATURE_LANGS, SIGNATURE_TEXTS, URL, signature_lang

# Order of the form and of the history lines; `{name}` in the greetings is the only placeholder.
FIELDS = {
    "header": "Шапка письма",
    "greeting_named": "Приветствие, если имя известно ({name} — имя из «Имя <адрес>»)",
    "greeting_anonymous": "Приветствие, если имени нет ({name} — обращение ниже)",
    "name_default": "Обращение, если имени нет (его же подставляет {{name}} в тексте)",
    "closing": "Строка перед подписью",
    "name": "Название группы (оно же имя отправителя)",
    "about": "Строка о группе",
    "channel": "Подпись ссылки на канал",
    "link_channel": "Ссылка на канал",
    "group": "Подпись ссылки на группу",
    "link_group": "Ссылка на группу",
    "site": "Подпись ссылки на сайт",
    "link_site": "Ссылка на сайт",
}
FIELD_MAX = 200
ABOUT_MAX = 400
# Before templates had versions, these four were section settings; version 1 keeps what was saved there.
LEGACY_SETTINGS = {
    "greeting_default": ("ru", "name_default"),
    "link_channel": (None, "link_channel"),
    "link_group": (None, "link_group"),
    "link_site": (None, "link_site"),
}


@dataclass(frozen=True)
class Change:
    lang: str
    field: str
    before: str
    after: str


def default_template() -> dict[str, dict[str, str]]:
    return {lang: dict(SIGNATURE_TEXTS[lang]) for lang in SIGNATURE_LANGS}


def first_version(saved_settings: dict[str, str]) -> dict[str, dict[str, str]]:
    """Version 1: the texts from the code plus whatever the owner had saved in the old settings form."""
    template = default_template()
    for key, (only_lang, field) in LEGACY_SETTINGS.items():
        value = saved_settings.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        for lang in [only_lang] if only_lang else list(SIGNATURE_LANGS):
            template[lang][field] = value
    return template


def complete(template: dict) -> dict[str, dict[str, str]]:
    """Fields a stored version lacks come from the code, so a field added later never breaks a letter."""
    full = default_template()
    for lang in full:
        stored = template.get(lang) if isinstance(template.get(lang), dict) else {}
        full[lang].update({key: str(value) for key, value in stored.items() if key in FIELDS})
    return full


def clean(value: str) -> str:
    """One line: the name goes into the From header, so a line break must not survive."""
    return " ".join(value.split())


def parse_form(form: dict[str, str], current: dict) -> tuple[str, dict[str, dict[str, str]], list[str]]:
    """One language of the template from the form; the other languages stay as they are."""
    lang = signature_lang(form.get("lang"))
    updated = complete(current)
    errors = []
    for field, caption in FIELDS.items():
        value = clean(form.get(field, ""))
        limit = ABOUT_MAX if field == "about" else FIELD_MAX
        if not value:
            errors.append(f"«{caption}» не может быть пустым.")
        elif len(value) > limit:
            errors.append(f"«{caption}» длиннее {limit} знаков.")
        elif field.startswith("link_") and not URL.fullmatch(value):
            errors.append(f"«{caption}» должна начинаться с https://.")
        else:
            updated[lang][field] = value
    return lang, updated, errors


def restore_lang(current: dict, old: dict, lang: str) -> dict[str, dict[str, str]]:
    """The rollback button sits in one language's tab, so only that language comes back."""
    restored = complete(current)
    restored[lang] = complete(old)[lang]
    return restored


def changes(before: dict | None, after: dict) -> list[Change]:
    """Field by field, in form order; against no earlier version nothing is listed."""
    if before is None:
        return []
    old, new = complete(before), complete(after)
    return [
        Change(lang, field, old[lang][field], new[lang][field])
        for lang in SIGNATURE_LANGS
        for field in FIELDS
        if old[lang][field] != new[lang][field]
    ]
