from alta_feedback.mail_view import Delivery, inbox_line, journal_lines, mailings, outcome, when


def audit(action: str, entry_id: int = 1, at: str = "2026-11-29T18:06:00Z", **detail) -> dict:
    return {"id": entry_id, "tg_id": 9000001, "name": "Ivan Testov", "action": action, "at": at,
            "detail": detail}


def sent_row(draft_id: int, recipient: str, ok: bool = True, test: bool = False) -> dict:
    return {"draft_id": draft_id, "tg_id": 9000001, "name": "Ivan Testov", "recipient": recipient,
            "subject": "Новости", "at": "2026-11-29T18:06:00Z", "test": int(test), "ok": int(ok),
            "error": "" if ok else "Resend 500"}


def test_time_is_shown_in_belgrade() -> None:
    assert when("2026-11-29T18:06:00Z") == "29 ноя, 19:06"


def test_one_failed_letter_says_why() -> None:
    assert outcome((Delivery("a@example.com", False, "Resend 500"),)) == ("не ушло: Resend 500", False)


def test_partial_mailing_counts_what_went() -> None:
    rows = (Delivery("a@example.com", True), Delivery("b@example.com", False))
    assert outcome(rows) == ("ушло 1 из 2", False)


def test_old_test_entry_takes_its_address_from_the_sent_letters() -> None:
    lines = journal_lines([audit("test", draft=4, subject="Новости", sent=1, of=1)], [],
                          {4: [sent_row(4, "me@example.com", test=True)]}, {})
    assert (lines[0].to, lines[0].result) == ("me@example.com", "ушло")


def test_role_change_names_the_person_and_the_new_role() -> None:
    lines = journal_lines([audit("role", user=9000002, role="sender")], [], {}, {9000002: "Petr Testov"})
    assert (lines[0].what, lines[0].result) == ("смена роли: Petr Testov", "может рассылать")


def test_incoming_letters_are_in_the_journal_feed() -> None:
    item = {"id": 3, "received_at": "2026-11-29T19:00:00Z", "from_addr": "a@example.com", "from_name": "",
            "subject": "Вопрос", "status": "new"}
    lines = journal_lines([audit("login")], [item], {}, {})
    assert [line.kind for line in lines] == ["inbox", "access"]


def test_inbox_line_without_subject_still_reads() -> None:
    item = {"id": 3, "received_at": "2026-11-29T19:00:00Z", "from_addr": "a@example.com", "from_name": "",
            "subject": "", "status": "answered"}
    assert inbox_line(item).what == "пришло письмо «без темы»"


def test_filter_keeps_only_tests() -> None:
    entries = [audit("login"), audit("test", entry_id=2, draft=4, to="me@example.com", sent=1)]
    assert [line.kind for line in journal_lines(entries, [], {}, {}, "tests")] == ["test"]


def test_mailings_group_letters_of_one_draft() -> None:
    rows = [sent_row(7, "a@example.com"), sent_row(7, "b@example.com", ok=False),
            sent_row(8, "me@example.com")]
    assert [(item.draft_id, item.good, item.failed) for item in mailings(rows)] == [(7, 1, 1), (8, 1, 0)]
