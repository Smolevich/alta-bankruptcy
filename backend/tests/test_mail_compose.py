from datetime import UTC, datetime, timedelta

import pytest

from alta_feedback.mail_compose import (
    DEFAULT_SETTINGS,
    Recipient,
    Usage,
    body_html,
    check_limits,
    confirmation_ok,
    content_hash,
    draft_errors,
    draft_version,
    headroom,
    is_mass,
    is_test_fresh,
    letter_for,
    parse_recipients,
    parse_settings,
    self_test_passed,
    signature_for,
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


def test_russian_letter_without_a_name_uses_the_default_greeting() -> None:
    letter = letter_for("Тема", "Текст", PETR, signature_for("ru"))
    assert letter.greeting == "Здравствуйте, уважаемый вкладчик!"


def test_variables_are_filled_per_recipient() -> None:
    letter = letter_for("Для {{name}}", "Адрес: {{ email }}", IVAN, signature_for("ru"))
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
    verdict = check_limits([IVAN], usage(recipient_day={IVAN.email: 1}), SETTINGS, may_send_many=True)
    assert IVAN.email in verdict.skipped


def test_reply_in_a_thread_the_person_started_is_not_limited_per_day() -> None:
    state = usage(recipient_day={IVAN.email: 3}, thread_recipients=frozenset({IVAN.email}))
    assert check_limits([IVAN], state, SETTINGS, may_send_many=True).allowed == [IVAN]


def test_identical_letter_is_not_sent_twice_to_the_same_person() -> None:
    verdict = check_limits([IVAN], usage(duplicates=frozenset({IVAN.email})), SETTINGS, may_send_many=True)
    assert IVAN.email in verdict.skipped


def many(count: int) -> list[Recipient]:
    return [Recipient(f"user{index}@example.com") for index in range(count)]


def test_mass_letter_needs_the_mailing_role() -> None:
    assert check_limits(many(6), usage(), SETTINGS, may_send_many=False).blocked


def test_mass_letter_from_a_sender_needs_confirmation() -> None:
    verdict = check_limits(many(6), usage(), SETTINGS, may_send_many=True)
    assert (verdict.blocked, verdict.needs_confirm) == ([], True)


def test_press_list_of_57_fits_the_default_limits_in_one_send() -> None:
    verdict = check_limits(many(57), usage(global_day=1), SETTINGS, may_send_many=True)
    assert (verdict.blocked, len(verdict.allowed)) == ([], 57)


def test_hourly_limit_per_person_blocks_the_send() -> None:
    assert check_limits(
        [IVAN], usage(author_hour=SETTINGS["per_user_hour"]), SETTINGS, may_send_many=True,
    ).blocked


def test_daily_limit_per_person_blocks_the_send() -> None:
    assert check_limits(
        many(3), usage(author_day=SETTINGS["per_user_day"] - 2), SETTINGS, may_send_many=True,
    ).blocked


def test_global_daily_cap_stops_the_send() -> None:
    assert check_limits(many(2), usage(global_day=89), SETTINGS, may_send_many=True).over_global


def test_test_to_self_ignores_the_per_recipient_rule() -> None:
    verdict = check_limits(
        [IVAN], usage(recipient_day={IVAN.email: 5}), SETTINGS, may_send_many=False, test=True,
    )
    assert verdict.allowed == [IVAN]


def test_test_to_self_still_counts_against_the_global_cap() -> None:
    assert check_limits([IVAN], usage(global_day=90), SETTINGS, may_send_many=False, test=True).over_global


def settings_form(**changes: str) -> dict[str, str]:
    return {**{key: str(value) for key, value in DEFAULT_SETTINGS.items()}, **changes}


def test_settings_number_is_saved_as_a_number() -> None:
    assert parse_settings(settings_form(global_day="50"), SETTINGS)[0]["global_day"] == 50


@pytest.mark.parametrize("name", ['Группа "ALTA", вкладчики', "Группа, вкладчики"])
def test_sender_name_is_quoted_so_commas_do_not_split_the_header(name: str) -> None:
    assert from_address(name, "contact@alta.smolevich.com").startswith('"Группа')


NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


def version(**changes: str) -> str:
    fields = {"subject": "Тема", "body": "Текст", "template": "<html>"} | changes
    return draft_version(fields["subject"], fields["body"], fields["template"], signature_for("ru"))


def test_version_changes_with_the_body() -> None:
    assert version() != version(body="Текст!")


def test_version_changes_with_the_template() -> None:
    assert version() != version(template="<html><b>")


def test_version_changes_with_the_signature_language() -> None:
    serbian = draft_version("Тема", "Текст", "<html>", signature_for("sr"))
    assert serbian != version()


def test_version_changes_with_an_edited_template() -> None:
    edited = signature_for("ru", {"ru": {"link_site": "https://example.com"}})
    linked = draft_version("Тема", "Текст", "<html>", edited)
    assert linked != version()


def test_serbian_signature_is_the_one_from_the_letters_to_aod() -> None:
    sign = signature_for("sr")
    expected = ("Група поверилаца ALTA BANKE A.D. BEOGRAD – U STEČAJU", "S poštovanjem,")
    assert (sign.name, sign.closing) == expected


def test_unknown_signature_language_is_serbian() -> None:
    assert signature_for("xx").lang == "sr"


def test_version_is_stable_for_the_same_letter() -> None:
    assert version() == version()


def test_two_addresses_are_a_mass_send() -> None:
    assert is_mass(2, test=False)


def test_single_letter_is_not_a_mass_send() -> None:
    assert not is_mass(1, test=False)


def test_test_to_self_is_not_a_mass_send() -> None:
    assert not is_mass(5, test=True)


def test_unconfirmed_test_does_not_open_the_send() -> None:
    assert not self_test_passed(NOW - timedelta(hours=1), None, NOW)


def test_confirmation_older_than_the_latest_test_does_not_count() -> None:
    assert not self_test_passed(NOW - timedelta(minutes=5), NOW - timedelta(minutes=10), NOW)


def test_confirmed_fresh_test_opens_the_send() -> None:
    assert self_test_passed(NOW - timedelta(minutes=10), NOW - timedelta(minutes=5), NOW)


def test_confirmed_test_older_than_a_day_does_not_count() -> None:
    assert not self_test_passed(NOW - timedelta(hours=25), NOW - timedelta(hours=24), NOW)


def test_test_is_fresh_within_a_day() -> None:
    assert is_test_fresh(NOW - timedelta(hours=23), NOW)


def test_test_expires_after_a_day() -> None:
    assert not is_test_fresh(NOW - timedelta(hours=25), NOW)


def test_no_test_is_not_fresh() -> None:
    assert not is_test_fresh(None, NOW)


@pytest.mark.parametrize("typed", ["", "5", "07x", "-7"])
def test_confirmation_needs_the_exact_number(typed: str) -> None:
    assert not confirmation_ok(typed, 7)


def test_confirmation_accepts_the_number_with_spaces() -> None:
    assert confirmation_ok(" 7 ", 7)


def test_headroom_never_goes_below_zero() -> None:
    room = headroom(Usage(author_hour=0, author_day=SETTINGS["per_user_day"] + 10, global_day=10), SETTINGS)
    assert (room.author_day, room.global_day) == (0, 80)


SERBIAN_BODY = "Poštovani članovi Studentske liste!\n\nŠaljemo vam novosti o isplati."


def test_serbian_letter_has_no_russian_greeting() -> None:
    assert "Здравствуйте" not in letter_for("Tema", "Novosti o isplati.", PETR, signature_for("sr")).greeting


def test_serbian_letter_greets_in_serbian() -> None:
    assert letter_for("Tema", "Novosti o isplati.", PETR, signature_for("sr")).greeting == "Poštovani,"


def test_serbian_letter_header_is_serbian() -> None:
    assert signature_for("sr").header == "ALTA — štediše"


def test_serbian_name_variable_does_not_fall_back_to_russian() -> None:
    letter = letter_for("Tema", "Poštovani {{name}},", PETR, signature_for("sr"))
    assert letter.body_text == "Poštovani deponente,"


def test_english_letter_greets_in_english() -> None:
    assert letter_for("Subject", "News.", IVAN, signature_for("en")).greeting == "Dear Ivan Testov,"


@pytest.mark.parametrize(
    "body",
    [
        SERBIAN_BODY,
        "Uvaženi deponenti,\nnovosti.",
        "Уважаемые вкладчики!\nНовости.",
        "Здравствуйте, {{name}}.\n\nНовости по выплате.",
        "Добрый день! Новости.",
        "Dear depositors,\nnews.",
        "  Hello all,\nnews.",
        "Драги депоненти,\nновости.",
        "Доброго дня! Новости.",
    ],
)
def test_text_with_its_own_salutation_gets_no_second_greeting(body: str) -> None:
    assert letter_for("Тема", body, IVAN, signature_for("sr")).greeting == ""


def test_own_salutation_is_kept_as_typed() -> None:
    assert letter_for("Tema", SERBIAN_BODY, IVAN, signature_for("sr")).body_text == SERBIAN_BODY


def test_salutation_in_the_middle_of_the_text_does_not_cancel_the_greeting() -> None:
    body = "Новости.\n\nЗдравствуйте — так начинается письмо банка."
    assert letter_for("Тема", body, IVAN, signature_for("ru")).greeting == "Здравствуйте, Ivan Testov!"


@pytest.mark.parametrize(
    "body", ["History of the case.", "Hi-tech scanners.", "Дорога к выплате.", "Pozdravljamo odluku suda."]
)
def test_word_starting_like_a_salutation_is_not_one(body: str) -> None:
    assert letter_for("Subject", body, IVAN, signature_for("en")).greeting == "Dear Ivan Testov,"


def test_greeting_can_be_switched_off() -> None:
    assert letter_for("Tema", "Novosti.", IVAN, signature_for("sr"), no_greeting=True).greeting == ""


def test_version_changes_with_the_greeting_switch() -> None:
    on = draft_version("Тема", "Текст", "tpl", signature_for("sr"))
    assert on != draft_version("Тема", "Текст", "tpl", signature_for("sr"), no_greeting=True)
