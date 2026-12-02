"""Questions to AOD (Agencija za osiguranje depozita): form parsing, moderator edits and page texts.

The working group collects them, removes duplicates and questions AOD has already answered, and sends
the rest to AOD as one weekly batch. Nothing here is public: questions are seen only in the admin.
"""

import re
from dataclasses import dataclass

from alta_feedback.accounts import scrub_pii

QUESTION_MAX = 1500
EMAIL_MAX = 200
COMMENT_MAX = 1000
TOPICS = ("payout", "over_limit", "accounts", "documents", "nonresidents", "other")
# The weekly cycle: duplicates and already answered questions stay out of the batch, sent ones are done.
STATUSES = ("new", "in_review", "duplicate", "answered", "sent", "rejected", "test", "spam")
ADMIN_STATUSES = {
    "new": "новый", "in_review": "сверяем", "duplicate": "повтор", "answered": "AOD уже ответил",
    "sent": "отправлен в AOD", "rejected": "отклонён", "test": "тест", "spam": "спам",
}
EDITOR_FIELDS = ("status", "comment")
LANGS = ("ru", "en", "sr")
# Deliberately loose: the address is only for our reply, a typo is the author's loss, not a security issue.
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


@dataclass(frozen=True)
class AodQuestion:
    topic: str
    question: str
    email: str
    lang: str


def clean_question(raw: str) -> str:
    """Line breaks stay, runs of spaces and blank lines collapse; numbers that look like personal data go."""
    lines = (" ".join(line.split()) for line in raw.replace("\r\n", "\n").split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return scrub_pii(text)


def parse_question(form: dict[str, str], lang: str = "ru") -> tuple[AodQuestion, list[str]]:
    """Builds a question from form fields and returns it with errors in the page language."""
    msg = TEXTS[lang]["errors"]
    question = clean_question(form.get("question") or "")
    topic = (form.get("topic") or "").strip()
    email = (form.get("email") or "").strip()
    errors: list[str] = []
    if topic not in TOPICS:
        errors.append(msg["topic"])
    if not question:
        errors.append(msg["question"])
    elif len(question) > QUESTION_MAX:
        errors.append(msg["question_long"].format(QUESTION_MAX))
    if email and (len(email) > EMAIL_MAX or not EMAIL.fullmatch(email)):
        errors.append(msg["email"])
    return AodQuestion(topic, question, email, lang), errors


def parse_editor_update(body: object) -> tuple[dict[str, str], str | None]:
    """Status and private comment from the admin; the second value is the error."""
    if not isinstance(body, dict):
        return {}, "нужен JSON-объект"
    changes = {key: body[key] for key in EDITOR_FIELDS if key in body}
    if not changes:
        return {}, f"нужно хотя бы одно поле из {list(EDITOR_FIELDS)}"
    if any(not isinstance(value, str) for value in changes.values()):
        return {}, "значения — строки"
    changes = {key: value.strip() for key, value in changes.items()}
    if "status" in changes and changes["status"] not in STATUSES:
        return {}, f"status: одно из {list(STATUSES)}"
    if len(changes.get("comment", "")) > COMMENT_MAX:
        return {}, f"comment: не длиннее {COMMENT_MAX} знаков"
    return changes, None


def page_path(lang: str) -> str:
    return "/voprosy-aod/" if lang == "ru" else f"/{lang}/voprosy-aod/"


def faq_path(lang: str) -> str:
    return "/voprosy/" if lang == "ru" else f"/{lang}/voprosy/"


def site_home(lang: str) -> str:
    return "/" if lang == "ru" else f"/{lang}/"


TEXTS: dict[str, dict] = {
    "ru": {
        "html_lang": "ru",
        "title": "Вопрос в AOD",
        "lead": (
            "AOD — Агентство по страхованию вкладов (Agencija za osiguranje depozita). "
            "Рабочая группа вкладчиков собирает вопросы к нему и отправляет их одним письмом."
        ),
        "how_title": "Как это работает",
        "how": [
            "Вы пишете вопрос своими словами.",
            "Раз в неделю убираем повторы и проверяем, не ответил ли AOD на такой вопрос раньше.",
            "Остальные вопросы отправляем в AOD одним списком.",
        ],
        "faq": "Сначала загляните в «Вопросы и ответы» — может быть, ответ уже есть.",
        "faq_link": "Вопросы и ответы",
        "f_topic": "Тема",
        "topics": {
            "payout": "Выплата страховой суммы (до 50 000 €)",
            "over_limit": "Требование сверх 50 000 €",
            "accounts": "Счета и банки",
            "documents": "Документы",
            "nonresidents": "Нерезиденты",
            "other": "Другое",
        },
        "f_question": "Вопрос",
        "f_question_hint": "До {} знаков",
        "f_email": "E-mail для ответа",
        "f_email_hint": "Можно не указывать. Нужен, только чтобы написать вам, когда придёт ответ. "
                        "Не публикуется и в AOD не передаётся",
        "privacy": (
            "Не пишите имя, JMBG, номера паспорта и счетов. Цифры, похожие на такие номера, мы стираем."
        ),
        "trap": "Не заполняйте это поле",
        "submit": "Отправить вопрос",
        "sent": "Спасибо, вопрос принят (№{}). Он попадёт в недельный свод.",
        "back": "← на сайт",
        "limit_title": "Слишком много вопросов подряд",
        "limit": "С одного адреса принимаем не больше пяти вопросов в час. Попробуйте позже.",
        "errors": {
            "topic": "Выберите тему.",
            "question": "Напишите вопрос.",
            "question_long": "Вопрос длиннее {} знаков — сократите его.",
            "email": "E-mail выглядит неправильно — проверьте его или оставьте поле пустым.",
        },
    },
    "en": {
        "html_lang": "en",
        "title": "A question to AOD",
        "lead": (
            "AOD is the Deposit Insurance Agency of Serbia (Agencija za osiguranje depozita). "
            "The depositors' working group collects questions to it and sends them in one letter."
        ),
        "how_title": "How it works",
        "how": [
            "You write your question in your own words.",
            "Once a week we remove repeats and check whether AOD has already answered the same question.",
            "We send the remaining questions to AOD as one list.",
        ],
        "faq": "Please check «Questions and answers» first — the answer may already be there.",
        "faq_link": "Questions and answers",
        "f_topic": "Topic",
        "topics": {
            "payout": "Payout of the insured amount (up to €50,000)",
            "over_limit": "Claim above €50,000",
            "accounts": "Accounts and banks",
            "documents": "Documents",
            "nonresidents": "Non-residents",
            "other": "Other",
        },
        "f_question": "Question",
        "f_question_hint": "Up to {} characters",
        "f_email": "E-mail for the answer",
        "f_email_hint": "Optional. Only used to tell you when an answer arrives. "
                        "Not published and not passed to AOD",
        "privacy": (
            "Do not write your name, JMBG, passport or account numbers. "
            "We erase digits that look like such numbers."
        ),
        "trap": "Leave this field empty",
        "submit": "Send the question",
        "sent": "Thank you, your question is received (No. {}). It will go into the weekly batch.",
        "back": "← to the site",
        "limit_title": "Too many questions in a row",
        "limit": "We accept at most five questions an hour from one address. Please try later.",
        "errors": {
            "topic": "Choose a topic.",
            "question": "Write your question.",
            "question_long": "The question is longer than {} characters — please shorten it.",
            "email": "The e-mail looks wrong — check it or leave the field empty.",
        },
    },
    "sr": {
        "html_lang": "sr-Latn",
        "title": "Pitanje za AOD",
        "lead": (
            "AOD je Agencija za osiguranje depozita. Radna grupa štediša prikuplja pitanja za Agenciju "
            "i šalje ih u jednom pismu."
        ),
        "how_title": "Kako to funkcioniše",
        "how": [
            "Napišete pitanje svojim rečima.",
            "Jednom nedeljno uklanjamo ponavljanja i proveravamo da li je AOD već odgovorio na isto pitanje.",
            "Ostala pitanja šaljemo Agenciji kao jedan spisak.",
        ],
        "faq": "Prvo pogledajte „Pitanja i odgovori“ — možda odgovor već postoji.",
        "faq_link": "Pitanja i odgovori",
        "f_topic": "Tema",
        "topics": {
            "payout": "Isplata osiguranog iznosa (do 50.000 €)",
            "over_limit": "Potraživanje iznad 50.000 €",
            "accounts": "Računi i banke",
            "documents": "Dokumenta",
            "nonresidents": "Nerezidenti",
            "other": "Drugo",
        },
        "f_question": "Pitanje",
        "f_question_hint": "Do {} znakova",
        "f_email": "E-mail za odgovor",
        "f_email_hint": "Nije obavezno. Služi samo da vam javimo kada stigne odgovor. "
                        "Ne objavljuje se i ne prosleđuje se Agenciji",
        "privacy": (
            "Ne pišite ime, JMBG, broj pasoša ni brojeve računa. "
            "Cifre koje liče na takve brojeve brišemo."
        ),
        "trap": "Ne popunjavajte ovo polje",
        "submit": "Pošalji pitanje",
        "sent": "Hvala, pitanje je primljeno (br. {}). Ući će u nedeljni pregled.",
        "back": "← na sajt",
        "limit_title": "Previše pitanja zaredom",
        "limit": "Sa jedne adrese primamo najviše pet pitanja na sat. Pokušajte kasnije.",
        "errors": {
            "topic": "Izaberite temu.",
            "question": "Napišite pitanje.",
            "question_long": "Pitanje je duže od {} znakova — skratite ga.",
            "email": "E-mail ne izgleda ispravno — proverite ga ili ostavite polje prazno.",
        },
    },
}
