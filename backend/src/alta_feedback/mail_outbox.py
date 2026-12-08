"""Outgoing mail of the «Почта» section: compose → preview → send, test to self, settings, the letter
template with its versions, sent log.

«Отправить» exists only on the preview page, which shows every letter as its recipient will see it.
"""

import hashlib
import html
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime

from jinja2 import Environment
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData, UploadFile
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

from alta_feedback.mail_auth import OWNER, REPLIER, SENDER
from alta_feedback.mail_compose import (
    EMAIL,
    NUMBER_SETTINGS,
    SIGNATURE_LANGS,
    VARIABLES,
    Letter,
    Recipient,
    Signature,
    Verdict,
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
    signature_lang,
    starts_with_greeting,
)
from alta_feedback.mail_files import FILES_MAX, TOTAL_MAX, Attachment, check_attachments
from alta_feedback.mail_inbound import quoted, reply_headers, reply_subject
from alta_feedback.mail_notice import (
    START_NOTICE_FROM,
    Run,
    dry_run_text,
    finished_text,
    notice_chats,
    person,
    started_text,
)
from alta_feedback.mail_send import BLOCKED, DEFAULT_FROM, DELIVERED, Outgoing
from alta_feedback.mail_template import (
    ABOUT_MAX,
    FIELD_MAX,
    FIELDS,
    changes,
    complete,
    parse_form,
    restore_lang,
)
from alta_feedback.mail_view import mailings

PREFIX = "/pochta"
PREVIEWS_SHOWN = 10
SAMPLES_SHOWN = 3
SITE = "https://alta.smolevich.com"
# Inside the preview frame the letter's own inline styles must work; the frame is sandboxed, so its
# links do not navigate this page.
PREVIEW_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; form-action 'self'; "
    "frame-ancestors 'none'; base-uri 'none'"
)
# The compose page alone runs our own script: it re-renders the preview as the text is typed.
COMPOSE_CSP = PREVIEW_CSP.replace(
    "default-src 'none';", "default-src 'none'; script-src 'self'; connect-src 'self';"
)

type Render = Callable[..., HTMLResponse]
type Guard = Callable[..., Callable[[Request], Awaitable[Response]]]


def letter_parts(templates: Environment, letter: Letter, reply_to: str, sign: Signature) -> tuple[str, str]:
    context = {"letter": letter, "reply_to": reply_to, "sign": sign}
    return (
        templates.get_template("email/letter.html").render(**context),
        templates.get_template("email/letter.txt").render(**context),
    )


def draft_letter(draft: dict, recipient: Recipient, sign: Signature) -> Letter:
    return letter_for(draft["subject"], draft["body"], recipient, sign, draft["no_greeting"])


def idempotency_key(draft_id: int, email: str) -> str:
    return f"alta-mail-{draft_id}-{hashlib.sha256(email.encode()).hexdigest()[:24]}"


def samples[T](items: list[T], count: int = SAMPLES_SHOWN) -> list[T]:
    """First, middle and last: a broken name in the middle of a list shows up too."""
    if len(items) <= count:
        return list(items)
    picks = sorted({round(index * (len(items) - 1) / (count - 1)) for index in range(count)})
    return [items[index] for index in picks]


def outbox_routes(render: Render, guarded: Guard, state_of: Callable, templates: Environment) -> list[Route]:
    def reply_to(request: Request) -> str:
        return getattr(state_of(request).sender, "address", DEFAULT_FROM)

    template_source = "".join(
        templates.loader.get_source(templates, name)[0] for name in ("email/letter.html", "email/letter.txt")
    ) if templates.loader else ""

    def sign_of(request: Request, lang: str) -> Signature:
        """The letter's language in the current template version."""
        return signature_for(lang, state_of(request).store.template())

    def version_of(request: Request, draft: dict) -> str:
        files = tuple(f"{item['name']}:{item['sha256']}" for item in draft.get("files", []))
        return draft_version(
            draft["subject"], draft["body"], template_source, sign_of(request, draft["signature_lang"]),
            files, draft["no_greeting"],
        )

    def mass(draft: dict) -> bool:
        return is_mass(len(draft["recipients"]), bool(draft["test"]))

    def tested(request: Request, draft: dict) -> datetime | None:
        """When the author got a test of this very version within the last day, else None."""
        at = state_of(request).store.last_test(draft["tg_id"], version_of(request, draft))
        return at if is_test_fresh(at, request.app.state.clock()) else None

    def approved(request: Request, draft: dict) -> bool:
        """The mass-send gate: a fresh test of this very version that its author confirmed afterwards."""
        store, version = state_of(request).store, version_of(request, draft)
        return self_test_passed(
            store.last_test(draft["tg_id"], version),
            store.latest_test_confirmed(draft["tg_id"], version),
            request.app.state.clock(),
        )

    def verdict_for(request: Request, draft: dict, viewer) -> Verdict:
        mail, now = state_of(request), request.app.state.clock()
        digest = content_hash(draft["subject"], draft["body"])
        usage = mail.store.usage(draft["tg_id"], draft["recipients"], digest, now)
        incoming = mail.store.incoming(draft["inbound_id"]) if draft.get("inbound_id") else None
        if incoming is not None:
            # A reply in a thread the person started is not limited per day for that person.
            usage = replace(usage, thread_recipients=frozenset({incoming["from_addr"]}))
        return check_limits(
            draft["recipients"], usage, mail.store.settings(), viewer.can(SENDER), test=bool(draft["test"])
        )

    def sample_html(request: Request, values: dict, incoming: dict | None) -> str:
        """The letter as its first recipient would get it; with nobody named yet, the default greeting."""
        if incoming is not None:
            recipient = Recipient(incoming["from_addr"], incoming["from_name"])
        else:
            found = parse_recipients(values.get("to", ""))[0]
            recipient = found[0] if found else Recipient("", "")
        sign = sign_of(request, values.get("signature_lang") or "")
        letter = letter_for(
            values.get("subject", ""), values.get("body", ""), recipient, sign,
            bool(values.get("no_greeting")),
        )
        return letter_parts(templates, letter, reply_to(request), sign)[0]

    def compose_form(
        request: Request, viewer, values: dict, errors: list[str], status_code: int = 200,
        incoming: dict | None = None,
    ) -> HTMLResponse:
        return render(
            "mail_compose.html",
            csp=COMPOSE_CSP,
            incoming=incoming,
            status_code=status_code,
            viewer=viewer,
            values=values,
            errors=errors,
            variables=VARIABLES,
            signature_langs=SIGNATURE_LANGS,
            signature_lang=signature_lang(values.get("signature_lang")),
            signatures={code: sign_of(request, code) for code in SIGNATURE_LANGS},
            reply_to=reply_to(request),
            sample=sample_html(request, values, incoming),
            files_max=FILES_MAX,
            total_mb=TOTAL_MAX // (1024 * 1024),
        )

    async def compose(request: Request, viewer) -> Response:
        if not viewer.can(SENDER):
            return render("mail_denied.html", status_code=403, viewer=viewer)
        return compose_form(request, viewer, {}, [])

    async def live_preview(request: Request, viewer) -> Response:
        """The compose page's preview frame, re-rendered as the text changes; nothing is saved."""
        form = {key: str(value) for key, value in (await request.form()).items()}
        inbound_id = int(form["inbound_id"]) if form.get("inbound_id", "").isdigit() else None
        incoming = state_of(request).store.incoming(inbound_id) if inbound_id else None
        if incoming is None and not viewer.can(SENDER):
            return render("mail_denied.html", status_code=403, viewer=viewer)
        headers = {"Content-Security-Policy": PREVIEW_CSP, "Cache-Control": "no-store"}
        return HTMLResponse(sample_html(request, form, incoming), headers=headers)

    async def reply_form(request: Request, viewer) -> Response:
        incoming = state_of(request).store.incoming(int(request.path_params["inbox_id"]))
        if incoming is None:
            return render("mail_denied.html", status_code=404, viewer=viewer)
        who = incoming["from_name"] or incoming["from_addr"]
        values = {
            "subject": reply_subject(incoming["subject"]),
            "body": quoted(incoming["text"], who, incoming["sent_at"] or incoming["received_at"]),
        }
        return compose_form(request, viewer, values, [], incoming=incoming)

    async def preview_create(request: Request, viewer) -> Response:
        """Saves the draft and opens its preview; a test goes only to the author's own address."""
        mail, now = state_of(request), request.app.state.clock()
        raw = await request.form()
        form = {key: str(value) for key, value in raw.items() if not isinstance(value, UploadFile)}
        test = form.get("mode") == "test"
        subject, body = form.get("subject", ""), form.get("body", "")
        errors = draft_errors(subject, body)
        files, file_errors = await uploaded_files(raw)
        errors += file_errors
        if files and not mail.store.has_room_for(sum(len(item.data) for item in files)):
            errors.append("На сервере не хватает места для вложений. Напишите Стасу.")
        inbound_id = int(form["inbound_id"]) if form.get("inbound_id", "").isdigit() else None
        incoming = mail.store.incoming(inbound_id) if inbound_id else None
        if inbound_id and incoming is None:
            return render("mail_denied.html", status_code=404, viewer=viewer)
        if test:
            own = viewer.user.get("test_email") or ""
            recipients = [Recipient(own, viewer.user["name"])] if own else []
            if not own:
                errors.append("Сначала укажите свой адрес для тестов в настройках раздела.")
        elif incoming is not None:
            # A reply goes only to whoever wrote to us; the address is not taken from the form.
            recipients = [Recipient(incoming["from_addr"], incoming["from_name"])]
        elif not viewer.can(SENDER):
            return render("mail_denied.html", status_code=403, viewer=viewer)
        else:
            recipients, recipient_errors = parse_recipients(form.get("to", ""))
            errors += recipient_errors
        if errors:
            return compose_form(request, viewer, form, errors, status_code=400, incoming=incoming)
        author = viewer.user["tg_id"]
        lang = signature_lang(form.get("signature_lang"))
        draft_id = mail.store.add_draft(
            author, recipients, subject, body, test, now, inbound_id, lang, bool(form.get("no_greeting"))
        )
        mail.store.add_draft_files(draft_id, files)
        return RedirectResponse(f"{PREFIX}/drafts/{draft_id}", status_code=303)

    def own_draft(request: Request, viewer) -> dict | None:
        draft = state_of(request).store.draft(int(request.path_params["draft_id"]))
        if draft is None or (draft["tg_id"] != viewer.user["tg_id"] and not viewer.is_owner):
            return None
        return draft

    def viewable_draft(request: Request, viewer) -> dict | None:
        """Own drafts, plus for mass senders any letter that already left: «Рассылки» links to it.
        Past "ready" its page has no actions, and every action route still checks ownership."""
        draft = state_of(request).store.draft(int(request.path_params["draft_id"]))
        if draft is None:
            return None
        if draft["tg_id"] == viewer.user["tg_id"] or viewer.is_owner:
            return draft
        return draft if viewer.can(SENDER) and draft["status"] != "ready" else None

    async def draft_page(request: Request, viewer) -> Response:
        draft = viewable_draft(request, viewer)
        if draft is None:
            return render("mail_denied.html", status_code=404, viewer=viewer)
        sign = sign_of(request, draft["signature_lang"])
        previews = []
        for recipient in draft["recipients"][:PREVIEWS_SHOWN]:
            letter = draft_letter(draft, recipient, sign)
            html, text = letter_parts(templates, letter, reply_to(request), sign)
            previews.append({"letter": letter, "html": html, "text": text})
        return render(
            "mail_preview.html",
            csp=PREVIEW_CSP,
            viewer=viewer,
            draft=draft,
            signature_langs=SIGNATURE_LANGS,
            signature=sign,
            previews=previews,
            more=max(0, len(draft["recipients"]) - PREVIEWS_SHOWN),
            verdict=verdict_for(request, draft, viewer),
            sent=state_of(request).store.sent_of(draft["id"]),
            problem=request.query_params.get("problem", ""),
            mass=mass(draft),
            own_greeting=not draft["no_greeting"] and starts_with_greeting(draft["body"]),
            tested_at=tested(request, draft),
            approved=approved(request, draft),
        )

    async def confirm_view(request: Request, viewer) -> Response:
        """The last screen before a mass send: how many, three letters as sent, what is left for today."""
        mail, now = state_of(request), request.app.state.clock()
        draft = own_draft(request, viewer)
        if draft is None or draft["tg_id"] != viewer.user["tg_id"] or not mass(draft):
            return render("mail_denied.html", status_code=404, viewer=viewer)
        back = f"{PREFIX}/drafts/{draft['id']}"
        if draft["status"] != "ready":
            return RedirectResponse(back, status_code=303)
        if not approved(request, draft):
            return RedirectResponse(f"{back}?problem=untested", status_code=303)
        verdict = verdict_for(request, draft, viewer)
        if verdict.blocked:
            return RedirectResponse(f"{back}?problem=blocked", status_code=303)
        settings, sign = mail.store.settings(), sign_of(request, draft["signature_lang"])
        shown = []
        for recipient in samples(verdict.allowed):
            letter = draft_letter(draft, recipient, sign)
            html = letter_parts(templates, letter, reply_to(request), sign)[0]
            shown.append({"letter": letter, "html": html})
        digest = content_hash(draft["subject"], draft["body"])
        usage = mail.store.usage(draft["tg_id"], draft["recipients"], digest, now)
        return render(
            "mail_confirm.html",
            csp=PREVIEW_CSP,
            viewer=viewer,
            draft=draft,
            verdict=verdict,
            samples=shown,
            room=headroom(usage, settings),
            settings=settings,
            problem=request.query_params.get("problem", ""),
            dry_run=request.query_params.get("dry_run") == "1",
        )

    async def self_test(request: Request, viewer) -> Response:
        """«Отправить тест себе» from a preview: the same subject and text, only to the author's address."""
        mail, now = state_of(request), request.app.state.clock()
        draft = own_draft(request, viewer)
        if draft is None or draft["tg_id"] != viewer.user["tg_id"]:
            return render("mail_denied.html", status_code=403, viewer=viewer)
        back = f"{PREFIX}/drafts/{draft['id']}"
        own = viewer.user.get("test_email") or ""
        if not own:
            return RedirectResponse(f"{back}?problem=no_test_email", status_code=303)
        recipients = [Recipient(own, viewer.user["name"])]
        test_id = mail.store.add_draft(
            viewer.user["tg_id"], recipients, draft["subject"], draft["body"], True, now,
            draft.get("inbound_id"), draft["signature_lang"], draft["no_greeting"],
        )
        mail.store.share_draft_files(draft["id"], test_id)
        test = mail.store.draft(test_id) or {}
        verdict = verdict_for(request, test, viewer)
        if verdict.blocked or not mail.store.claim_draft(test_id, viewer.user["tg_id"]):
            return RedirectResponse(f"{back}?problem=blocked", status_code=303)
        delivered = await run_in_threadpool(deliver, request, test, verdict.allowed)
        mail.store.finish_draft(test_id, "sent" if delivered else "failed")
        mail.store.audit(
            viewer.user["tg_id"], "test", request.app.state.clock(),
            draft=test_id, of_draft=draft["id"], subject=draft["subject"][:80], to=own, sent=delivered,
        )
        outcome = "tested=1" if delivered else "problem=test_failed"
        return RedirectResponse(f"{back}?{outcome}", status_code=303)

    async def approve_test(request: Request, viewer) -> Response:
        """«Письмо пришло, всё в порядке»: only after a fresh test of this version reached the author."""
        mail, now = state_of(request), request.app.state.clock()
        draft = own_draft(request, viewer)
        if draft is None or draft["tg_id"] != viewer.user["tg_id"] or not mass(draft):
            return render("mail_denied.html", status_code=404, viewer=viewer)
        back = f"{PREFIX}/drafts/{draft['id']}"
        if tested(request, draft) is None:
            return RedirectResponse(f"{back}?problem=untested", status_code=303)
        mail.store.approve_test(viewer.user["tg_id"], version_of(request, draft), now)
        mail.store.audit(
            viewer.user["tg_id"], "test_ok", now, draft=draft["id"], subject=draft["subject"][:80]
        )
        return RedirectResponse(back, status_code=303)

    def deliver(request: Request, draft: dict, allowed: list[Recipient]) -> int:
        """Sends one letter per recipient and records each attempt; returns how many went out."""
        mail, sign = state_of(request), sign_of(request, draft["signature_lang"])
        digest = content_hash(draft["subject"], draft["body"])
        version = version_of(request, draft)
        incoming = mail.store.incoming(draft["inbound_id"]) if draft.get("inbound_id") else None
        headers = reply_headers(incoming) if incoming and not draft["test"] else {}
        names = [item["name"] for item in draft.get("files", [])]
        try:
            attachments = mail.store.attachments_of(draft)
        except OSError:
            # A file gone from disk fails the letter instead of leaving the draft «sending» for ever.
            for recipient in allowed:
                mail.store.record_sent(
                    draft, recipient.email, digest, False, "", "вложение пропало с сервера",
                    request.app.state.clock(), version, names,
                )
            return 0
        delivered = 0
        for recipient in allowed:
            letter = draft_letter(draft, recipient, sign)
            html, text = letter_parts(templates, letter, reply_to(request), sign)
            outgoing = Outgoing(
                sign.name,
                recipient.email,
                letter.subject,
                html,
                text,
                idempotency_key(draft["id"], recipient.email),
                headers,
                attachments,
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
                version,
                names,
            )
            delivered += int(result.ok)
        return delivered

    def warn_owner(request: Request, viewer, verdict: Verdict) -> None:
        mail, now = state_of(request), request.app.state.clock()
        if mail.store.notified_today("limit_hit", now):
            return
        mail.store.audit(viewer.user["tg_id"], "limit_hit", now, wanted=len(verdict.allowed))
        notify(
            request,
            [mail.config.owner_id],
            "Почта ALTA: общий дневной лимит писем исчерпан, отправка остановлена. "
            f"Пытался отправить: {person(viewer.user)}, {len(verdict.allowed)} писем. "
            "Лимит меняется в настройках раздела.",
        )

    def notify(request: Request, chats: list[int], text: str) -> None:
        """Bot messages; a 403 (Start never pressed) is remembered so the section can ask for it."""
        mail, now = state_of(request), request.app.state.clock()
        for chat in chats:
            outcome = mail.notifier(chat, text)
            if outcome in (DELIVERED, BLOCKED):
                mail.store.set_bot_reach(chat, outcome == BLOCKED, now)

    def mass_send(request: Request, viewer, draft: dict, allowed: list[Recipient], dry_run: bool) -> None:
        """Audit entry first, so both notices link to it; then the letters, then the outcome."""
        mail, now = state_of(request), request.app.state.clock()
        entry = mail.store.audit(
            viewer.user["tg_id"], "dry_run" if dry_run else "mass_send", now,
            draft=draft["id"], subject=draft["subject"][:80], of=len(allowed),
        )
        link = f"{SITE}{PREFIX}/journal/{entry}"
        run = Run(draft["subject"][:80], len(allowed), person(viewer.user), now, link)
        if dry_run:
            notify(request, [viewer.user["tg_id"]], dry_run_text(run))
            return
        chats = notice_chats(mail.config.owner_id, mail.store.users())
        if len(allowed) >= START_NOTICE_FROM:
            notify(request, chats, started_text(run))
        delivered = deliver(request, draft, allowed)
        mail.store.finish_draft(draft["id"], "sent" if delivered else "failed")
        mail.store.update_audit(entry, sent=delivered, failed=len(allowed) - delivered)
        notify(request, chats, finished_text(run, delivered, len(allowed) - delivered))

    async def send(request: Request, viewer) -> Response:
        mail = state_of(request)
        draft = own_draft(request, viewer)
        if draft is None or draft["tg_id"] != viewer.user["tg_id"]:
            return render("mail_denied.html", status_code=403, viewer=viewer)
        # A replier may only answer incoming mail (docs/ops.md); the role may have been taken away
        # after a plain letter was prepared, so it is checked here and not only at compose.
        if not draft["test"] and not draft.get("inbound_id") and not viewer.can(SENDER):
            return render("mail_denied.html", status_code=403, viewer=viewer)
        back = f"{PREFIX}/drafts/{draft['id']}"
        verdict = verdict_for(request, draft, viewer)
        if verdict.over_global:
            await run_in_threadpool(warn_owner, request, viewer, verdict)
        if verdict.blocked:
            return RedirectResponse(f"{back}?problem=blocked", status_code=303)
        if mass(draft):
            return await confirmed_mass_send(request, viewer, draft, verdict)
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

    async def confirmed_mass_send(request: Request, viewer, draft: dict, verdict: Verdict) -> Response:
        mail, form = state_of(request), await request.form()
        back = f"{PREFIX}/drafts/{draft['id']}"
        # The role is checked on every send: it may have been taken away after the draft was prepared.
        if not viewer.can(SENDER):
            return render("mail_denied.html", status_code=403, viewer=viewer)
        if not approved(request, draft):
            return RedirectResponse(f"{back}?problem=untested", status_code=303)
        if not confirmation_ok(str(form.get("count") or ""), len(verdict.allowed)):
            return RedirectResponse(f"{back}/confirm?problem=count", status_code=303)
        dry_run = form.get("dry_run") == "1" and viewer.is_owner
        if dry_run:
            await run_in_threadpool(mass_send, request, viewer, draft, verdict.allowed, True)
            return RedirectResponse(f"{back}/confirm?dry_run=1", status_code=303)
        if not mail.store.claim_draft(draft["id"], viewer.user["tg_id"]):
            return RedirectResponse(f"{back}?problem=taken", status_code=303)
        await run_in_threadpool(mass_send, request, viewer, draft, verdict.allowed, False)
        return RedirectResponse(back, status_code=303)

    async def set_test_email(request: Request, viewer) -> Response:
        """A new test address works only after its owner opens the link sent to it: otherwise «тест
        себе» would send any text from contact@ to any address."""
        mail, tg_id = state_of(request), viewer.user["tg_id"]
        email = str((await request.form()).get("test_email") or "").strip().lower()
        if email and not EMAIL.fullmatch(email):
            return settings_view(request, viewer, status_code=400, test_problem=True)
        if not email or email == viewer.user.get("test_email"):
            mail.store.set_test_email(tg_id, email)
            return RedirectResponse(f"{PREFIX}/settings?saved=1", status_code=303)
        token = secrets.token_urlsafe(24)
        mail.store.propose_test_email(tg_id, email, token)
        letter = test_email_letter(sign_of(request, "ru").name, email, token)
        result = await run_in_threadpool(mail.sender, letter)
        mail.store.audit(tg_id, "test_email", request.app.state.clock(), to=email, sent=result.ok)
        outcome = "pending=1" if result.ok else "problem=confirm"
        return RedirectResponse(f"{PREFIX}/settings?{outcome}", status_code=303)

    async def confirm_test_email(request: Request, viewer) -> Response:
        mail = state_of(request)
        email = mail.store.confirm_test_email(viewer.user["tg_id"], request.path_params["token"])
        if email is None:
            return RedirectResponse(f"{PREFIX}/settings?problem=confirm", status_code=303)
        mail.store.audit(viewer.user["tg_id"], "test_email_confirmed", request.app.state.clock(), to=email)
        return RedirectResponse(f"{PREFIX}/settings?saved=1", status_code=303)

    async def sent_page(request: Request, viewer) -> Response:
        return render("mail_sent.html", viewer=viewer, items=mailings(state_of(request).store.sent_log()))

    def settings_view(
        request: Request, viewer, status_code: int = 200, values: dict | None = None,
        errors: list[str] | None = None, test_problem: bool = False,
    ) -> HTMLResponse:
        """Everyone who may reply sets their own test address here; the section settings are the owner's."""
        query = request.query_params
        return render(
            "mail_settings.html",
            status_code=status_code,
            viewer=viewer,
            values=values or state_of(request).store.settings(),
            errors=errors or [],
            numbers=NUMBER_SETTINGS,
            saved=query.get("saved") == "1" and not errors,
            pending=query.get("pending") == "1",
            confirm_problem=query.get("problem") == "confirm",
            test_problem=test_problem,
        )

    async def settings_page(request: Request, viewer) -> Response:
        return settings_view(request, viewer)

    async def settings_save(request: Request, viewer) -> Response:
        mail = state_of(request)
        form = {key: str(value) for key, value in (await request.form()).items()}
        values, errors = parse_settings(form, mail.store.settings())
        if errors:
            return settings_view(request, viewer, status_code=400, values={**values, **form}, errors=errors)
        mail.store.save_settings(values)
        mail.store.audit(viewer.user["tg_id"], "settings", request.app.state.clock())
        return RedirectResponse(f"{PREFIX}/settings?saved=1", status_code=303)

    def template_view(
        request: Request, viewer, status_code: int = 200, lang: str = "", values: dict | None = None,
        errors: list[str] | None = None,
    ) -> HTMLResponse:
        """One language of the current template, editable by the owner, and every version with its changes."""
        store, query = state_of(request).store, request.query_params
        lang = signature_lang(lang or query.get("lang"))
        versions = store.template_versions()
        history = [
            {**version, "changes": changes(older["texts"] if older else None, version["texts"])}
            for version, older in zip(versions, [*versions[1:], None], strict=True)
        ]
        current = complete(versions[0]["texts"] if versions else {})
        return render(
            "mail_template.html",
            status_code=status_code,
            viewer=viewer,
            lang=lang,
            langs=SIGNATURE_LANGS,
            fields=FIELDS,
            values=values or current[lang],
            errors=errors or [],
            history=history,
            saved=query.get("saved", ""),
            unchanged=query.get("unchanged") == "1",
            field_max=FIELD_MAX,
            about_max=ABOUT_MAX,
        )

    async def template_page(request: Request, viewer) -> Response:
        return template_view(request, viewer)

    async def template_save(request: Request, viewer) -> Response:
        """Every save that changes something is a new version; letters use it from the next render on."""
        mail, now = state_of(request), request.app.state.clock()
        form = {key: str(value) for key, value in (await request.form()).items()}
        current = mail.store.template()
        lang, updated, errors = parse_form(form, current)
        if errors:
            return template_view(request, viewer, 400, lang, form, errors)
        if not changes(current, updated):
            return RedirectResponse(f"{PREFIX}/template?lang={lang}&unchanged=1", status_code=303)
        version = mail.store.add_template_version(updated, viewer.user["tg_id"], now)
        mail.store.audit(viewer.user["tg_id"], "template", now, version=version, lang=lang)
        return RedirectResponse(f"{PREFIX}/template?lang={lang}&saved={version}", status_code=303)

    async def template_restore(request: Request, viewer) -> Response:
        """A rollback adds the old texts of one language as the newest version; the history never changes."""
        mail, now = state_of(request), request.app.state.clock()
        old = mail.store.template_version(int(request.path_params["version_id"]))
        if old is None:
            return render("mail_denied.html", status_code=404, viewer=viewer)
        lang = signature_lang(str((await request.form()).get("lang") or ""))
        current = mail.store.template()
        restored = restore_lang(current, old["texts"], lang)
        if not changes(current, restored):
            return RedirectResponse(f"{PREFIX}/template?lang={lang}&unchanged=1", status_code=303)
        author = viewer.user["tg_id"]
        version = mail.store.add_template_version(restored, author, now, restored_from=old["id"])
        mail.store.audit(author, "template_restore", now, version=version, restored_from=old["id"], lang=lang)
        return RedirectResponse(f"{PREFIX}/template?lang={lang}&saved={version}", status_code=303)

    return [
        Route(f"{PREFIX}/compose", guarded(compose, needs=REPLIER), methods=["GET"]),
        Route(f"{PREFIX}/inbox/{{inbox_id:int}}/reply", guarded(reply_form, needs=REPLIER), methods=["GET"]),
        Route(f"{PREFIX}/compose", guarded(preview_create, needs=REPLIER), methods=["POST"]),
        Route(f"{PREFIX}/compose/preview", guarded(live_preview, needs=REPLIER), methods=["POST"]),
        Route(f"{PREFIX}/drafts/{{draft_id:int}}", guarded(draft_page, needs=REPLIER), methods=["GET"]),
        Route(f"{PREFIX}/drafts/{{draft_id:int}}/send", guarded(send, needs=REPLIER), methods=["POST"]),
        Route(f"{PREFIX}/drafts/{{draft_id:int}}/confirm", guarded(confirm_view, needs=SENDER)),
        Route(f"{PREFIX}/drafts/{{draft_id:int}}/test", guarded(self_test, needs=REPLIER), methods=["POST"]),
        Route(
            f"{PREFIX}/drafts/{{draft_id:int}}/test-ok", guarded(approve_test, needs=SENDER), methods=["POST"]
        ),
        Route(f"{PREFIX}/me/test-email", guarded(set_test_email, needs=REPLIER), methods=["POST"]),
        Route(
            f"{PREFIX}/me/test-email/confirm/{{token}}", guarded(confirm_test_email, needs=REPLIER),
            methods=["GET"],
        ),
        Route(f"{PREFIX}/sent", guarded(sent_page, needs=SENDER), methods=["GET"]),
        Route(f"{PREFIX}/settings", guarded(settings_page, needs=REPLIER), methods=["GET"]),
        Route(f"{PREFIX}/settings", guarded(settings_save, needs=OWNER), methods=["POST"]),
        Route(f"{PREFIX}/template", guarded(template_page, needs=SENDER), methods=["GET"]),
        Route(f"{PREFIX}/template", guarded(template_save, needs=OWNER), methods=["POST"]),
        Route(
            f"{PREFIX}/template/{{version_id:int}}/restore", guarded(template_restore, needs=OWNER),
            methods=["POST"],
        ),
    ]


async def uploaded_files(form: FormData) -> tuple[list[Attachment], list[str]]:
    """Files from the compose form; an empty file input sends one nameless part, which is skipped.

    Reading stops past the size cap, so an oversized upload is not held in memory whole.
    """
    parts = [item for item in form.getlist("attachments") if isinstance(item, UploadFile) and item.filename]
    found = []
    for part in parts:
        data = await part.read(TOTAL_MAX + 1)
        found.append((part.filename or "", data))
    return check_attachments(found)


def test_email_letter(sender_name: str, email: str, token: str) -> Outgoing:
    """Fixed text: the address is not yet known to be the admin's, so nothing they typed goes into it."""
    link = f"{SITE}{PREFIX}/me/test-email/confirm/{token}"
    text = (
        "Этот адрес указали как адрес для тестовых писем в разделе «Почта» на alta.smolevich.com.\n"
        f"Если это вы, откройте ссылку, войдя в раздел: {link}\n"
        "Если нет — просто удалите это письмо."
    )
    body = "".join(f"<p>{html.escape(line)}</p>" for line in text.split("\n"))
    return Outgoing(sender_name, email, "Подтвердите адрес для тестов", body, text, f"test-email-{token}")
