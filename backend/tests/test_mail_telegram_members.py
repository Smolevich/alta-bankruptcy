import io
import json
import urllib.error
import urllib.parse

import pytest

from alta_feedback import mail_auth
from alta_feedback.mail_auth import MailConfig, TelegramMembers

CONFIG = MailConfig("123456:test-token", "alta_test_bot", "-1009000000000", 9000001)
ADMIN_ID = 9000002
OTHER_ID = 9000003
PARTICIPANT_ID_INVALID = (400, "Bad Request: PARTICIPANT_ID_INVALID")


class FakeBotApi:
    """Bot API as urlopen sees it: method name -> JSON result, or (code, description) for an error."""

    def __init__(self, answers: dict[str, object]) -> None:
        self.answers = answers
        self.calls: list[str] = []

    def __call__(self, url: str, timeout: float) -> io.BytesIO:
        method = urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1]
        self.calls.append(method)
        answer = self.answers[method]
        if isinstance(answer, tuple):
            code, description = answer
            body = json.dumps({"ok": False, "error_code": code, "description": description}).encode()
            raise urllib.error.HTTPError(url, code, description, {}, io.BytesIO(body))
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps({"ok": True, "result": answer}).encode())


def admins_list(*ids: int) -> list[dict]:
    return [{"status": "administrator", "user": {"id": user_id, "is_bot": False}} for user_id in ids]


@pytest.fixture
def bot_api(monkeypatch) -> FakeBotApi:
    api = FakeBotApi({})
    monkeypatch.setattr(mail_auth.urllib.request, "urlopen", api)
    return api


def test_participant_id_invalid_for_a_listed_admin_lets_in(bot_api) -> None:
    # 08.12.2026: getChatMember said PARTICIPANT_ID_INVALID for admins that getChatAdministrators listed.
    bot_api.answers.update(
        getChatMember=PARTICIPANT_ID_INVALID, getChatAdministrators=admins_list(ADMIN_ID),
    )
    assert TelegramMembers(CONFIG)(ADMIN_ID).admin is True


def test_participant_id_invalid_for_someone_not_in_the_admin_list_is_a_no(bot_api) -> None:
    bot_api.answers.update(
        getChatMember=PARTICIPANT_ID_INVALID, getChatAdministrators=admins_list(ADMIN_ID),
    )
    assert TelegramMembers(CONFIG)(OTHER_ID).admin is False


def test_both_telegram_calls_failing_is_unknown_not_a_no(bot_api) -> None:
    bot_api.answers.update(
        getChatMember=(400, "Bad Request: PARTICIPANT_ID_INVALID"),
        getChatAdministrators=(500, "Internal Server Error"),
    )
    answer = TelegramMembers(CONFIG)(ADMIN_ID)
    assert answer.admin is None and "PARTICIPANT_ID_INVALID" in answer.via


def test_network_failure_falls_back_to_the_admin_list(bot_api) -> None:
    bot_api.answers.update(
        getChatMember=urllib.error.URLError("timed out"), getChatAdministrators=admins_list(ADMIN_ID),
    )
    assert TelegramMembers(CONFIG)(ADMIN_ID).admin is True


def test_user_not_found_is_a_definite_no(bot_api) -> None:
    bot_api.answers.update(getChatMember=(400, "Bad Request: user not found"))
    assert TelegramMembers(CONFIG)(OTHER_ID).admin is False


def test_plain_member_status_is_a_no(bot_api) -> None:
    bot_api.answers.update(getChatMember={"status": "member", "user": {"id": OTHER_ID}})
    assert TelegramMembers(CONFIG)(OTHER_ID).admin is False


def test_admin_list_is_asked_once_for_a_burst_of_sign_ins(bot_api) -> None:
    bot_api.answers.update(
        getChatMember=PARTICIPANT_ID_INVALID, getChatAdministrators=admins_list(ADMIN_ID),
    )
    members = TelegramMembers(CONFIG)
    members(ADMIN_ID), members(OTHER_ID)
    assert bot_api.calls.count("getChatAdministrators") == 1


def test_admin_list_is_asked_again_after_the_cache_expires(bot_api) -> None:
    bot_api.answers.update(
        getChatMember=PARTICIPANT_ID_INVALID, getChatAdministrators=admins_list(ADMIN_ID),
    )
    moment = [0.0]
    members = TelegramMembers(CONFIG, clock=lambda: moment[0])
    members(ADMIN_ID)
    moment[0] = mail_auth.ADMINS_CACHE_TTL + 1
    members(ADMIN_ID)
    assert bot_api.calls.count("getChatAdministrators") == 2
