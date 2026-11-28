import pytest

from alta_feedback.mail_compose import (
    DEFAULT_SETTINGS,
    Recipient,
    Usage,
    body_html,
    check_limits,
    content_hash,
    draft_errors,
    letter_for,
    parse_recipients,
    parse_settings,
)
from alta_feedback.mail_send import from_address

SETTINGS = dict(DEFAULT_SETTINGS)
IVAN = Recipient("ivan@example.com", "Ivan Testov")
PETR = Recipient("petr@example.com")


def usage(**fields) -> Usage:
    return Usage(**{"author_hour": 0, "author_day": 0, "global_day": 0, **fields})


def test_named_address_gives_the_name() -> None:
    assert parse_recipients("Ivan Testov <Ivan@Example.com>")[0] == [IVAN]


def test_same_address_twice_is_one_recipient() -> None:
    assert len(parse_recipients("a@example.com, A@example.com\na@example.com")[0]) == 1


def test_not_an_address_is_reported() -> None:
    assert parse_recipients("ivan@example")[1]


def test_unknown_variable_is_an_error() -> None:
    assert any("{{phone}}" in error for error in draft_errors("Тема", "Ваш телефон {{phone}}"))


def test_name_falls_back_to_default_greeting() -> None:
    assert letter_for("Тема", "Текст", PETR, SETTINGS).greeting == "уважаемый вкладчик"


def test_variables_are_filled_per_recipient() -> None:
    letter = letter_for("Для {{name}}", "Адрес: {{ email }}", IVAN, SETTINGS)
    assert letter.body_text == "Адрес: ivan@example.com"


def test_body_markup_from_the_author_is_escaped() -> None:
    assert "<script>" not in body_html("<script>alert(1)</script>")


def test_https_link_in_body_becomes_clickable() -> None:
    assert 'href="https://alta.smolevich.com/vyplata/"' in body_html("См. https://alta.smolevich.com/vyplata/.")


def test_blank_line_starts_a_new_paragraph() -> None:
    assert body_html("один\n\nдва").count("<p ") == 2


def test_whitespace_changes_do_not_make_a_new_letter() -> None:
    assert content_hash("Тема", "Текст  письма\n") == content_hash("Тема ", "Текст письма")


def test_recipient_written_to_today_is_skipped() -> None:
    verdict = check_limits([IVAN], usage(recipient_day={IVAN.email: 1}), SETTINGS, is_owner=True)
    assert IVAN.email in verdict.skipped


def test_reply_in_a_thread_the_person_started_is_not_limited_per_day() -> None:
    state = usage(recipient_day={IVAN.email: 3}, thread_recipients=frozenset({IVAN.email}))
    assert check_limits([IVAN], state, SETTINGS, is_owner=True).allowed == [IVAN]


def test_identical_letter_is_not_sent_twice_to_the_same_person() -> None:
    verdict = check_limits([IVAN], usage(duplicates=frozenset({IVAN.email})), SETTINGS, is_owner=True)
    assert IVAN.email in verdict.skipped


def many(count: int) -> list[Recipient]:
    return [Recipient(f"user{index}@example.com") for index in range(count)]


def test_mass_letter_is_owner_only() -> None:
    assert check_limits(many(6), usage(), SETTINGS, is_owner=False).blocked


def test_mass_letter_from_owner_needs_confirmation() -> None:
    verdict = check_limits(many(6), usage(), SETTINGS, is_owner=True)
    assert (verdict.blocked, verdict.needs_confirm) == ([], True)


def test_hourly_limit_per_person_blocks_the_send() -> None:
    assert check_limits([IVAN], usage(author_hour=20), SETTINGS, is_owner=True).blocked


def test_daily_limit_per_person_blocks_the_send() -> None:
    assert check_limits(many(3), usage(author_day=48), SETTINGS, is_owner=True).blocked


def test_global_daily_cap_stops_the_send() -> None:
    assert check_limits(many(2), usage(global_day=89), SETTINGS, is_owner=True).over_global


def test_test_to_self_ignores_the_per_recipient_rule() -> None:
    verdict = check_limits([IVAN], usage(recipient_day={IVAN.email: 5}), SETTINGS, is_owner=False, test=True)
    assert verdict.allowed == [IVAN]


def test_test_to_self_still_counts_against_the_global_cap() -> None:
    assert check_limits([IVAN], usage(global_day=90), SETTINGS, is_owner=False, test=True).over_global


def settings_form(**changes: str) -> dict[str, str]:
    return {**{key: str(value) for key, value in DEFAULT_SETTINGS.items()}, **changes}


def test_settings_link_must_be_https() -> None:
    assert parse_settings(settings_form(link_site="http://alta.smolevich.com"), SETTINGS)[1]


def test_settings_number_is_saved_as_a_number() -> None:
    assert parse_settings(settings_form(global_day="50"), SETTINGS)[0]["global_day"] == 50


@pytest.mark.parametrize("name", ['Группа "ALTA", вкладчики', "Группа, вкладчики"])
def test_sender_name_is_quoted_so_commas_do_not_split_the_header(name: str) -> None:
    assert from_address(name, "contact@alta.smolevich.com").startswith('"Группа')
