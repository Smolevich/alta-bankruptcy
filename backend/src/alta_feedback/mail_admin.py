"""Server-side role grant for the «Почта» section, for people who have not signed in yet.

The owner raises roles on /pochta/users, but only for someone who already has a row there. This sets
the role ahead of the first sign-in; access itself still needs the group admin check or
`MAIL_EXTRA_TG_IDS`. Run on the server as the service user:

    DATA_DIR=/opt/alta-feedback/data python -m alta_feedback.mail_admin grant <tg_id> <role>
"""

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from alta_feedback.mail_auth import EDITABLE_ROLES
from alta_feedback.mail_store import MailStore
from alta_feedback.store import Store

# Journal entries made from the server have no signed-in author.
SERVER = 0


def grant(store: MailStore, tg_id: int, role: str, now: datetime) -> bool:
    if not store.grant(tg_id, role, now):
        return False
    store.audit(SERVER, "role", now, user=tg_id, role=role, via="server")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="alta_feedback.mail_admin")
    commands = parser.add_subparsers(dest="command", required=True)
    granting = commands.add_parser("grant", help="set a role by Telegram id")
    granting.add_argument("tg_id", type=int)
    granting.add_argument("role", choices=EDITABLE_ROLES)
    args = parser.parse_args(argv)
    store = MailStore(Store(Path(os.environ.get("DATA_DIR", "data")) / "feedback.db"))
    if not grant(store, args.tg_id, args.role, datetime.now(UTC)):
        print(f"{args.tg_id}: not changed (the owner's role is fixed by the configuration)")
        return 1
    print(f"{args.tg_id}: {args.role}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
