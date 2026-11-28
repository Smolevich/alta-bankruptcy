from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

from alta_feedback.mail_inbound import (
    parse_message,
    quoted,
    reply_headers,
    reply_subject,
    safe_filename,
    signature,
    signature_ok,
)

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
TS = str(int(NOW.timestamp()))


def letter(**headers: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = headers.pop("From", "Ivan Testov <ivan@example.com>")
    message["To"] = "contact@alta.smolevich.com"
    message["Subject"] = headers.pop("Subject", "Вопрос про выплату")
    message["Message-ID"] = headers.pop("Message_ID", "<abc@example.com>")
    for name, value in headers.items():
        message[name.replace("_", "-")] = value
    message.set_content("Добрый день!\nКогда выплата?")
    return message


def test_signed_body_is_accepted() -> None:
    assert signature_ok("s", TS, b"raw", signature("s", TS, b"raw"), NOW)


def test_changed_body_breaks_the_signature() -> None:
    assert not signature_ok("s", TS, b"raw!", signature("s", TS, b"raw"), NOW)


def test_old_signature_is_rejected() -> None:
    old = str(int((NOW - timedelta(minutes=6)).timestamp()))
    assert not signature_ok("s", old, b"raw", signature("s", old, b"raw"), NOW)


def test_no_secret_configured_rejects_everything() -> None:
    assert not signature_ok("", TS, b"raw", signature("", TS, b"raw"), NOW)


def test_letter_text_and_sender_are_read() -> None:
    parsed = parse_message(letter().as_bytes())
    assert (parsed.from_addr, parsed.from_name, parsed.text.strip()) == (
        "ivan@example.com", "Ivan Testov", "Добрый день!\nКогда выплата?",
    )


def test_reply_goes_to_reply_to_when_the_sender_sets_it() -> None:
    assert parse_message(letter(Reply_To="desk@example.com").as_bytes()).from_addr == "desk@example.com"


def test_attachment_is_kept_with_its_name() -> None:
    message = letter()
    message.add_attachment(b"%PDF-1.4", maintype="application", subtype="pdf", filename="prijava.pdf")
    attachment = parse_message(message.as_bytes()).attachments[0]
    assert (attachment.name, attachment.data) == ("prijava.pdf", b"%PDF-1.4")


def test_attachment_name_cannot_climb_directories() -> None:
    assert "/" not in safe_filename("../../etc/passwd", 1)


def test_letter_without_message_id_still_gets_a_stable_id() -> None:
    raw = letter(Message_ID="").as_bytes()
    assert parse_message(raw).message_id == parse_message(raw).message_id


def test_reply_subject_is_not_prefixed_twice() -> None:
    assert reply_subject("Re: Вопрос") == "Re: Вопрос"


def test_reply_threads_on_the_original_message_id() -> None:
    headers = reply_headers({"message_id": "<abc@example.com>", "references": "<root@example.com>"})
    expected = {"In-Reply-To": "<abc@example.com>", "References": "<root@example.com> <abc@example.com>"}
    assert headers == expected


def test_original_is_quoted_under_the_reply() -> None:
    assert "> Когда выплата?" in quoted("Добрый день!\nКогда выплата?", "Ivan", "28.11")
