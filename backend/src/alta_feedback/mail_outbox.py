"""Outgoing mail of the «Почта» section: compose → preview → send, test to self, settings, sent log.

«Отправить» exists only on the preview page, which shows every letter as its recipient will see it.
"""

import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import replace

from jinja2 import Environment
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

from alta_feedback.mail_auth import OWNER, REPLIER, SENDER
from alta_feedback.mail_compose import (
    EMAIL,
    NUMBER_SETTINGS,
    TEXT_SETTINGS,
    VARIABLES,
    Letter,
    Recipient,
    Verdict,
    check_limits,
    content_hash,
    draft_errors,
    letter_for,
    parse_recipients,
    parse_settings,
)
from alta_feedback.mail_inbound import quoted, reply_headers, reply_subject
from alta_feedback.mail_send import DEFAULT_FROM, Outgoing

PREFIX = "/pochta"
PREVIEWS_SHOWN = 10
# Inside the preview frame the letter's own inline styles must work; the frame is sandboxed, so its
# links do not navigate this page.
PREVIEW_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; form-action 'self'; "
    "frame-ancestors 'none'; base-uri 'none'"
)

type Render = Callable[..., HTMLResponse]
type Guard = Callable[..., Callable[[Request], Awaitable[Response]]]


def letter_parts(templates: Environment, letter: Letter, settings: dict, reply_to: str) -> tuple[str, str]:
    context = {"letter": letter, "settings": settings, "reply_to": reply_to}
    return (
        templates.get_template("email/letter.html").render(**context),
        templates.get_template("email/letter.txt").render(**context),
    )


def idempotency_key(draft_id: int, email: str) -> str:
    return f"alta-mail-{draft_id}-{hashlib.sha256(email.encode()).hexdigest()[:24]}"


def outbox_routes(render: Render, guarded: Guard, state_of: Callable, templates: Environment) -> list[Route]:
    def reply_to(request: Request) -> str:
        return getattr(state_of(request).sender, "address", DEFAULT_FROM)

    def verdict_for(request: Request, draft: dict, viewer) -> Verdict:
        mail, now = state_of(request), request.app.state.clock()
        digest = content_hash(draft["subject"], draft["body"])
        usage = mail.store.usage(draft["tg_id"], draft["recipients"], digest, now)
        incoming = mail.store.incoming(draft["inbound_id"]) if draft.get("inbound_id") else None
        if incoming is not None:
            # A reply in a thread the person started is not limited per day for that person.
            usage = replace(usage, thread_recipients=frozenset({incoming["from_addr"]}))
        return check_limits(
            draft["recipients"], usage, mail.store.settings(), viewer.is_owner, test=bool(draft["test"])
        )

    def compose_form(
        viewer, values: dict, errors: list[str], status_code: int = 200, incoming: dict | None = None,
    ) -> HTMLResponse:
        return render(
            "mail_compose.html",
            incoming=incoming,
            status_code=status_code,
            viewer=viewer,
            values=values,
            errors=errors,
            variables=VARIABLES,
        )

    async def compose(request: Request, viewer) -> Response:
        if not viewer.can(SENDER):
            return render("mail_denied.html", status_code=403, viewer=viewer)
        return compose_form(viewer, {}, [])

    async def reply_form(request: Request, viewer) -> Response:
        incoming = state_of(request).store.incoming(int(request.path_params["inbox_id"]))
        if incoming is None:
            return render("mail_denied.html", status_code=404, viewer=viewer)
        who = incoming["from_name"] or incoming["from_addr"]
        values = {
            "subject": reply_subject(incoming["subject"]),
            "body": quoted(incoming["text"], who, incoming["sent_at"] or incoming["received_at"]),
        }
        return compose_form(viewer, values, [], incoming=incoming)

    async def preview_create(request: Request, viewer) -> Response:
        """Saves the draft and opens its preview; a test goes only to the author's own address."""
        mail, now = state_of(request), request.app.state.clock()
        form = {key: str(value) for key, value in (await request.form()).items()}
        test = form.get("mode") == "test"
        subject, body = form.get("subject", ""), form.get("body", "")
        errors = draft_errors(subject, body)
        inbound_id = int(form["inbound_id"]) if form.get("inbound_id", "").isdigit() else None
        incoming = mail.store.incoming(inbound_id) if inbound_id else None
        if inbound_id and incoming is None:
            return render("mail_denied.html", status_code=404, viewer=viewer)
        if test:
            own = viewer.user.get("test_email") or ""
            recipients = [Recipient(own, viewer.user["name"])] if own else []
            if not own:
                errors.append("Сначала укажите свой адрес для тестов на главной странице раздела.")
        elif incoming is not None:
            # A reply goes only to whoever wrote to us; the address is not taken from the form.
            recipients = [Recipient(incoming["from_addr"], incoming["from_name"])]
        elif not viewer.can(SENDER):
            return render("mail_denied.html", status_code=403, viewer=viewer)
        else:
            recipients, recipient_errors = parse_recipients(form.get("to", ""))
            errors += recipient_errors
        if errors:
            return compose_form(viewer, form, errors, status_code=400, incoming=incoming)
        author = viewer.user["tg_id"]
        draft_id = mail.store.add_draft(author, recipients, subject, body, test, now, inbound_id)
        return RedirectResponse(f"{PREFIX}/drafts/{draft_id}", status_code=303)

    def own_draft(request: Request, viewer) -> dict | None:
        draft = state_of(request).store.draft(int(request.path_params["draft_id"]))
        if draft is None or (draft["tg_id"] != viewer.user["tg_id"] and not viewer.is_owner):
            return None
        return draft

    async def draft_page(request: Request, viewer) -> Response:
        draft = own_draft(request, viewer)
        if draft is None:
            return render("mail_denied.html", status_code=404, viewer=viewer)
        settings = state_of(request).store.settings()
        previews = []
        for recipient in draft["recipients"][:PREVIEWS_SHOWN]:
            letter = letter_for(draft["subject"], draft["body"], recipient, settings)
            html, text = letter_parts(templates, letter, settings, reply_to(request))
            previews.append({"letter": letter, "html": html, "text": text})
        return render(
            "mail_preview.html",
            csp=PREVIEW_CSP,
            viewer=viewer,
            draft=draft,
            previews=previews,
            more=max(0, len(draft["recipients"]) - PREVIEWS_SHOWN),
            verdict=verdict_for(request, draft, viewer),
            sent=state_of(request).store.sent_of(draft["id"]),
            problem=request.query_params.get("problem", ""),
        )

    def deliver(request: Request, draft: dict, allowed: list[Recipient]) -> int:
        """Sends one letter per recipient and records each attempt; returns how many went out."""
        mail, settings = state_of(request), state_of(request).store.settings()
        digest = content_hash(draft["subject"], draft["body"])
        incoming = mail.store.incoming(draft["inbound_id"]) if draft.get("inbound_id") else None
        headers = reply_headers(incoming) if incoming and not draft["test"] else {}
        delivered = 0
        for recipient in allowed:
            letter = letter_for(draft["subject"], draft["body"], recipient, settings)
            html, text = letter_parts(templates, letter, settings, reply_to(request))
            outgoing = Outgoing(
                str(settings["signature_name"]),
                recipient.email,
                letter.subject,
                html,
                text,
                idempotency_key(draft["id"], recipient.email),
                headers,
            )
            result = mail.sender(outgoing)
            mail.store.record_sent(
                draft,
                recipient.email,
                digest,
                result.ok,
                result.provider_id,
                result.error,
                request.app.state.clock(),
            )
            delivered += int(result.ok)
        return delivered

    def warn_owner(request: Request, viewer, verdict: Verdict) -> None:
        mail, now = state_of(request), request.app.state.clock()
        if mail.store.notified_today("limit_hit", now):
            return
        mail.store.audit(viewer.user["tg_id"], "limit_hit", now, wanted=len(verdict.allowed))
        who = viewer.user["name"] or viewer.user["username"] or viewer.user["tg_id"]
        mail.notifier(
            "Почта ALTA: общий дневной лимит писем исчерпан, отправка остановлена. "
            f"Пытался отправить: {who}, {len(verdict.allowed)} писем. Лимит меняется в настройках раздела."
        )

    async def send(request: Request, viewer) -> Response:
        mail = state_of(request)
        draft = own_draft(request, viewer)
        if draft is None or draft["tg_id"] != viewer.user["tg_id"]:
            return render("mail_denied.html", status_code=403, viewer=viewer)
        back = f"{PREFIX}/drafts/{draft['id']}"
        verdict = verdict_for(request, draft, viewer)
        if verdict.over_global:
            await run_in_threadpool(warn_owner, request, viewer, verdict)
        if verdict.blocked:
            return RedirectResponse(f"{back}?problem=blocked", status_code=303)
        if verdict.needs_confirm and (await request.form()).get("confirm") != "yes":
            return RedirectResponse(f"{back}?problem=confirm", status_code=303)
        if not mail.store.claim_draft(draft["id"], viewer.user["tg_id"]):
            return RedirectResponse(f"{back}?problem=taken", status_code=303)
        delivered = await run_in_threadpool(deliver, request, draft, verdict.allowed)
        mail.store.finish_draft(draft["id"], "sent" if delivered else "failed")
        if delivered and draft.get("inbound_id") and not draft["test"]:
            mail.store.mark_answered(draft["inbound_id"])
        mail.store.audit(
            viewer.user["tg_id"],
            "test" if draft["test"] else "send",
            request.app.state.clock(),
            draft=draft["id"],
            subject=draft["subject"][:80],
            sent=delivered,
            of=len(verdict.allowed),
        )
        return RedirectResponse(back, status_code=303)

    async def set_test_email(request: Request, viewer) -> Response:
        email = str((await request.form()).get("test_email") or "").strip().lower()
        if email and not EMAIL.fullmatch(email):
            return render("mail_home.html", status_code=400, viewer=viewer, test_problem=True)
        state_of(request).store.set_test_email(viewer.user["tg_id"], email)
        return RedirectResponse(f"{PREFIX}/?saved=1", status_code=303)

    async def sent_page(request: Request, viewer) -> Response:
        return render("mail_sent.html", viewer=viewer, items=state_of(request).store.sent_log())

    async def settings_page(request: Request, viewer) -> Response:
        return render(
            "mail_settings.html",
            viewer=viewer,
            values=state_of(request).store.settings(),
            errors=[],
            texts=TEXT_SETTINGS,
            numbers=NUMBER_SETTINGS,
            saved=request.query_params.get("saved") == "1",
        )

    async def settings_save(request: Request, viewer) -> Response:
        mail = state_of(request)
        form = {key: str(value) for key, value in (await request.form()).items()}
        values, errors = parse_settings(form, mail.store.settings())
        if errors:
            return render(
                "mail_settings.html",
                status_code=400,
                viewer=viewer,
                values={**values, **form},
                errors=errors,
                texts=TEXT_SETTINGS,
                numbers=NUMBER_SETTINGS,
                saved=False,
            )
        mail.store.save_settings(values)
        mail.store.audit(viewer.user["tg_id"], "settings", request.app.state.clock())
        return RedirectResponse(f"{PREFIX}/settings?saved=1", status_code=303)

    return [
        Route(f"{PREFIX}/compose", guarded(compose, needs=REPLIER), methods=["GET"]),
        Route(f"{PREFIX}/inbox/{{inbox_id:int}}/reply", guarded(reply_form, needs=REPLIER), methods=["GET"]),
        Route(f"{PREFIX}/compose", guarded(preview_create, needs=REPLIER), methods=["POST"]),
        Route(f"{PREFIX}/drafts/{{draft_id:int}}", guarded(draft_page, needs=REPLIER), methods=["GET"]),
        Route(f"{PREFIX}/drafts/{{draft_id:int}}/send", guarded(send, needs=REPLIER), methods=["POST"]),
        Route(f"{PREFIX}/me/test-email", guarded(set_test_email, needs=REPLIER), methods=["POST"]),
        Route(f"{PREFIX}/sent", guarded(sent_page, needs=OWNER), methods=["GET"]),
        Route(f"{PREFIX}/settings", guarded(settings_page, needs=OWNER), methods=["GET"]),
        Route(f"{PREFIX}/settings", guarded(settings_save, needs=OWNER), methods=["POST"]),
    ]
