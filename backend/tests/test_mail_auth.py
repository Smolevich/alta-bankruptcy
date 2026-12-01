from datetime import UTC, datetime, timedelta

import pytest

from alta_feedback.mail_auth import (
    OWNER,
    READER,
    REPLIER,
    SENDER,
    LoginError,
    UsedHashes,
    can,
    config_from_env,
    csrf_ok,
    csrf_token,
    is_admin,
    make_session,
    membership_state,
    read_session,
    same_origin,
    session_key,
    still_trusted,
    verify_login,
    widget_hash,
)

BOT_TOKEN = "123456:test-token"
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def signed(token: str = BOT_TOKEN, at: datetime = NOW, **fields: str) -> dict[str, str]:
    data = {"id": "9000001", "first_name": "Ivan", "username": "ivan_testov",
            "auth_date": str(int(at.timestamp())), **fields}
    return {**data, "hash": widget_hash(data, token)}


def test_widget_data_signed_by_our_bot_gives_the_user() -> None:
    assert verify_login(signed(), BOT_TOKEN, NOW).id == 9000001


def test_widget_data_signed_by_another_bot_is_rejected() -> None:
    with pytest.raises(LoginError, match="bad_signature"):
        verify_login(signed(token="999:other"), BOT_TOKEN, NOW)


def test_changed_field_breaks_the_signature() -> None:
    with pytest.raises(LoginError, match="bad_signature"):
        verify_login({**signed(), "id": "9000002"}, BOT_TOKEN, NOW)


def test_old_widget_data_is_rejected() -> None:
    with pytest.raises(LoginError, match="expired"):
        verify_login(signed(at=NOW - timedelta(minutes=6)), BOT_TOKEN, NOW)


def test_login_without_bot_token_is_rejected_even_with_a_matching_hash() -> None:
    with pytest.raises(LoginError):
        verify_login(signed(token=""), "", NOW)


def test_same_widget_hash_is_accepted_once() -> None:
    used = UsedHashes()
    assert [used.claim("h", NOW), used.claim("h", NOW)] == [True, False]


def test_session_cookie_round_trips() -> None:
    key = session_key(BOT_TOKEN)
    session = read_session(make_session(9000001, "sid1", key, NOW), key, NOW)
    assert (session.user_id, session.sid) == (9000001, "sid1")


def test_tampered_session_cookie_is_ignored() -> None:
    key = session_key(BOT_TOKEN)
    body, signature = make_session(9000001, "sid1", key, NOW).split(".")
    assert read_session(f"{body}x.{signature}", key, NOW) is None


def test_session_cookie_expires_after_twelve_hours() -> None:
    key = session_key(BOT_TOKEN)
    assert read_session(make_session(1, "s", key, NOW), key, NOW + timedelta(hours=12, minutes=1)) is None


def test_csrf_token_of_another_session_does_not_fit() -> None:
    key = session_key(BOT_TOKEN)
    mine = read_session(make_session(1, "mine", key, NOW), key, NOW)
    other = read_session(make_session(1, "other", key, NOW), key, NOW)
    assert not csrf_ok(key, mine, csrf_token(key, other))


def test_post_from_another_site_is_not_same_origin() -> None:
    assert not same_origin({"origin": "https://evil.example"}, "alta.smolevich.com")


def test_post_without_origin_or_referer_is_not_same_origin() -> None:
    assert not same_origin({}, "alta.smolevich.com")


@pytest.mark.parametrize(
    ("role", "needed", "allowed"),
    [(OWNER, SENDER, True), (SENDER, REPLIER, True), (REPLIER, SENDER, False), (READER, REPLIER, False)],
)
def test_higher_role_includes_lower(role: str, needed: str, allowed: bool) -> None:
    assert can(role, needed) is allowed


def test_recent_positive_check_lets_in_without_asking_telegram() -> None:
    checked = NOW - timedelta(minutes=3)
    assert membership_state(False, checked, checked, NOW) == "ok"


def test_old_check_asks_telegram_again() -> None:
    checked = NOW - timedelta(minutes=11)
    assert membership_state(False, checked, checked, NOW) == "check"


def test_owner_is_never_locked_out_by_membership() -> None:
    assert membership_state(True, None, None, NOW) == "ok"


def test_telegram_down_keeps_only_a_recently_confirmed_member() -> None:
    assert [still_trusted(NOW - timedelta(hours=1), NOW), still_trusted(NOW - timedelta(hours=3), NOW)] == [
        True, False,
    ]


@pytest.mark.parametrize(
    ("answer", "admin"),
    [
        ({"status": "creator"}, True),
        ({"status": "administrator"}, True),
        ({"status": "member"}, False),
        ({"status": "restricted", "is_member": True}, False),
        ({"status": "left"}, False),
        ({"status": "kicked"}, False),
    ],
)
def test_only_group_admins_may_sign_in(answer: dict, admin: bool) -> None:
    assert is_admin(answer) is admin


def test_section_is_off_until_everything_is_configured() -> None:
    assert not config_from_env({"MAIL_BOT_TOKEN": BOT_TOKEN, "MAIL_BOT_USERNAME": "x_bot"}).enabled


def test_exception_ids_are_read_from_the_environment() -> None:
    config = config_from_env({"MAIL_OWNER_TG_ID": "1", "MAIL_EXTRA_TG_IDS": "1981862339, 42 x"})
    assert config.extra_ids == frozenset({1981862339, 42})


def test_only_owner_and_exceptions_skip_the_group_check() -> None:
    config = config_from_env({"MAIL_OWNER_TG_ID": "1", "MAIL_EXTRA_TG_IDS": "2"})
    assert [config.skips_group_check(user) for user in (1, 2, 3)] == [True, True, False]


def test_form_post_with_null_origin_is_same_origin_by_fetch_site() -> None:
    headers = {"origin": "null", "sec-fetch-site": "same-origin"}
    assert same_origin(headers, "alta.smolevich.com")


def test_cross_site_fetch_is_refused_even_with_our_referer() -> None:
    headers = {"sec-fetch-site": "cross-site", "referer": "https://alta.smolevich.com/pochta/"}
    assert not same_origin(headers, "alta.smolevich.com")


def test_null_origin_without_fetch_site_is_refused() -> None:
    assert not same_origin({"origin": "null"}, "alta.smolevich.com")
