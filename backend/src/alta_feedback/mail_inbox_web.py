"""Inbox of the «Почта» section: the signed endpoint for the Email Worker, the letter page, its files."""

from collections.abc import Callable

from markupsafe import Markup
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from alta_feedback.mail_auth import READER
from alta_feedback.mail_inbound import (
    RAW_MAX,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    parse_message,
    signature_ok,
)
from alta_feedback.mail_letter import letter_document, linkify_text

PREFIX = "/pochta"
INBOUND_PATH = "/api/mail/inbound"
# The letter's own HTML is shown cleaned in a sandboxed frame: no scripts, and no remote images, so opening
# a letter does not tell its sender that it was read. Popups are allowed so its links open in a new tab.
LETTER_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; form-action 'self'; "
    "frame-ancestors 'none'; base-uri 'none'"
)
FILE_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}


def inbox_routes(render: Callable, guarded: Callable, state_of: Callable) -> list[Route]:
    async def receive(request: Request) -> Response:
        """Raw letter from the Worker, which has already forwarded it to Gmail: a refusal loses nothing."""
        mail, now = state_of(request), request.app.state.clock()
        raw = await request.body()
        if len(raw) > RAW_MAX:
            return JSONResponse({"error": "too_large"}, status_code=413)
        timestamp = request.headers.get(TIMESTAMP_HEADER, "")
        given = request.headers.get(SIGNATURE_HEADER, "")
        if not signature_ok(mail.inbound_secret, timestamp, raw, given, now):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        incoming = await run_in_threadpool(parse_message, raw, request.headers.get("x-envelope-to", ""))
        inbox_id = await run_in_threadpool(mail.store.add_incoming, incoming, now)
        return JSONResponse({"id": inbox_id, "duplicate": inbox_id is None}, status_code=201)

    async def letter_page(request: Request, viewer) -> Response:
        store = state_of(request).store
        incoming = store.incoming(int(request.path_params["inbox_id"]))
        if incoming is None:
            return render("mail_denied.html", status_code=404, viewer=viewer)
        return render(
            "mail_letter.html", csp=LETTER_CSP, viewer=viewer, letter=incoming, inbox=store.inbox(),
            letter_html=letter_document(incoming.get("html") or ""),
            letter_text=Markup(linkify_text(incoming.get("text") or "")),
        )

    async def letter_file(request: Request, viewer) -> Response:
        found = state_of(request).store.file_of(
            int(request.path_params["inbox_id"]), int(request.path_params["file_id"])
        )
        if found is None or not found[1].is_file():
            return render("mail_denied.html", status_code=404, viewer=viewer)
        meta, path = found
        # Always a download: an attached HTML or SVG must never render on our origin.
        return FileResponse(
            path, media_type="application/octet-stream", filename=meta["name"], headers=FILE_HEADERS,
            content_disposition_type="attachment",
        )

    return [
        Route(INBOUND_PATH, receive, methods=["POST"]),
        Route(f"{PREFIX}/inbox/{{inbox_id:int}}", guarded(letter_page, needs=READER), methods=["GET"]),
        Route(
            f"{PREFIX}/inbox/{{inbox_id:int}}/files/{{file_id:int}}",
            guarded(letter_file, needs=READER), methods=["GET"],
        ),
    ]
