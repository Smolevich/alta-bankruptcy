import io
import urllib.error
from datetime import UTC, datetime

import pytest

from alta_feedback import mail_send
from alta_feedback.mail_notice import Run, addresses, finished_text, notice_chats, person
from alta_feedback.mail_send import BLOCKED, DELIVERED, FAILED, TelegramNotifier

RUN = Run("Новости", 40, "Ivan Testov @ivan_testov", datetime(2026, 11, 29, 11, 5, tzinfo=UTC), "https://x/1")


def user(tg_id: int, role: str, active: int = 1) -> dict:
    return {"tg_id": tg_id, "role": role, "active": active, "name": "", "username": ""}


def test_finished_notice_states_counts() -> None:
    assert "40 адресов (ушло 38, ошибок 2)" in finished_text(RUN, 38, 2)


def test_finished_notice_names_the_initiator() -> None:
    assert "запустил(а) Ivan Testov @ivan_testov" in finished_text(RUN, 40, 0)


def test_finished_notice_uses_belgrade_time() -> None:
    assert "29.11.2026 12:05 (Белград)" in finished_text(RUN, 40, 0)


def test_finished_notice_links_the_journal_entry() -> None:
    assert finished_text(RUN, 40, 0).endswith("Журнал: https://x/1")


def test_person_without_username_is_just_the_name() -> None:
    assert person({"tg_id": 1, "name": "Ivan Testov", "username": ""}) == "Ivan Testov"


def test_notice_goes_to_owner_and_active_senders_only() -> None:
    users = [user(1, "owner"), user(2, "sender"), user(3, "replier"), user(4, "sender", active=0)]
    assert notice_chats(1, users) == [1, 2]


def answer_with(monkeypatch, error: Exception | None) -> None:
    def urlopen(*args, **kwargs):
        if error:
            raise error
        return io.BytesIO(b"{}")

    monkeypatch.setattr(mail_send.urllib.request, "urlopen", urlopen)


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://api.telegram.org", code, "x", {}, io.BytesIO(b""))


def test_notifier_reports_403_as_blocked(monkeypatch) -> None:
    answer_with(monkeypatch, http_error(403))
    assert TelegramNotifier("t")(9000001, "hi") == BLOCKED


def test_notifier_reports_other_errors_as_failed(monkeypatch) -> None:
    answer_with(monkeypatch, http_error(500))
    assert TelegramNotifier("t")(9000001, "hi") == FAILED


def test_notifier_reports_success(monkeypatch) -> None:
    answer_with(monkeypatch, None)
    assert TelegramNotifier("t")(9000001, "hi") == DELIVERED


@pytest.mark.parametrize(
    ("count", "text"),
    [(1, "1 адрес"), (2, "2 адреса"), (5, "5 адресов"), (11, "11 адресов"), (21, "21 адрес")],
)
def test_address_count_is_in_proper_russian(count: int, text: str) -> None:
    assert addresses(count) == text
