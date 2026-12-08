from datetime import UTC, datetime, timedelta

from alta_feedback.mail_store import MailStore
from alta_feedback.store import Store, iso

TESTED = datetime(2026, 12, 8, 12, 0, 5, tzinfo=UTC)
DRAFT = {"id": 1, "tg_id": 7, "subject": "Тест", "test": 1}


def store_with_legacy_approval(tmp_path, approved: datetime) -> MailStore:
    """A confirmation written before test_id existed: only its time is known."""
    store = MailStore(Store(tmp_path / "feedback.db"))
    store.record_sent(DRAFT, "me@example.com", "h", True, "id1", "", TESTED, version="v1")
    with store.store.connect() as db:
        db.execute("INSERT INTO mail_test_ok (tg_id, version, at) VALUES (7, 'v1', ?)", (iso(approved),))
    return store


def test_legacy_confirmation_in_the_same_second_as_the_test_does_not_count(tmp_path) -> None:
    assert not store_with_legacy_approval(tmp_path, TESTED).latest_test_confirmed(7, "v1")


def test_legacy_confirmation_after_the_test_counts(tmp_path) -> None:
    store = store_with_legacy_approval(tmp_path, TESTED + timedelta(seconds=1))
    assert store.latest_test_confirmed(7, "v1")
