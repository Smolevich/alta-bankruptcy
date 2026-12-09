"""The «Почта» section at /pochta/: Telegram sign-in for working-group admins and the role list."""

import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from jinja2 import Environment
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

from alta_feedback import mail_auth
from alta_feedback.mail_auth import (
    COOKIE,
    EDITABLE_ROLES,
    OWNER,
    ROLE_LABELS,
    SENDER,
    SESSION_TTL,
    LoginError,
    MailConfig,
    MemberCheck,
    Membership,
    Session,
    UsedHashes,
    can,
    csrf_ok,
    csrf_token,
    make_session,
    membership_state,
    read_session,
    same_origin,
    session_key,
    still_trusted,
    verify_login,
)
from alta_feedback.mail_inbound import inbound_secret_from_env
from alta_feedback.mail_inbox_web import inbox_routes
from alta_feedback.mail_outbox import outbox_routes
from alta_feedback.mail_send import Notifier, Sender, TelegramNotifier, resend_from_env
from alta_feedback.mail_store import MailStore, parse_time
from alta_feedback.mail_view import KINDS, drafts_in, journal_lines, when

PREFIX = "/pochta"
# The site-wide no-referrer makes the browser send `Origin: null` on our own forms; same-origin keeps
# the referrer off other sites and lets the POST check see where the form came from.
NOINDEX = {"X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "same-origin"}
# Pages of the section run no scripts; the sign-in page loads the Telegram widget, which draws its
# button in a frame from oauth.telegram.org, and the compose page its own preview script (COMPOSE_CSP).
PAGE_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; form-action 'self'; "
    "frame-ancestors 'none'; base-uri 'none'"
)
LOGIN_CSP = PAGE_CSP.replace(
    "img-src 'self' data:;",
    "img-src 'self' data:; script-src https://telegram.org; frame-src https://oauth.telegram.org;",
)
LOGIN_REASONS = {
    "bad_signature": "Не получилось проверить вход через Telegram. Попробуйте ещё раз.",
    "expired": "Вход устарел. Нажмите кнопку ещё раз.",
    "replayed": "Эта ссылка входа уже использована. Нажмите кнопку ещё раз.",
    "not_member": (
        "Вход открыт только администраторам рабочей группы ALTA. "
        "Если вам нужен доступ, напишите администратору группы."
    ),
    "unavailable": "Telegram сейчас не отвечает, проверить права в группе не вышло. Попробуйте позже.",
    "off": "Вход пока не включён.",
}
ACTION_LABELS = {
    "login": "вход", "login_failed": "вход не удался",
    "logout": "выход", "role": "смена роли", "member_lost": "больше не администратор группы",
    "send": "отправил письмо", "test": "тест себе", "limit_hit": "упёрся в общий лимит",
    "settings": "изменил настройки", "mass_send": "рассылка", "dry_run": "пробный прогон рассылки",
    "test_ok": "проверил тест",
    "template": "изменил шаблон письма", "template_restore": "вернул версию шаблона",
}


@dataclass(frozen=True)
class Viewer:
    session: Session
    user: dict
    csrf: str
    unread: int = 0

    @property
    def is_owner(self) -> bool:
        return self.user["role"] == OWNER

    def can(self, role: str) -> bool:
        return can(self.user["role"], role)


@dataclass
class MailState:
    config: MailConfig
    store: MailStore
    members: MemberCheck
    used: UsedHashes
    sender: Sender
    notifier: Notifier
    inbound_secret: str = ""

    @property
    def key(self) -> bytes:
        return session_key(self.config.bot_token)


def mail_routes(templates: Environment) -> list[Route]:
    templates.filters["when"] = when

    def render(name: str, csp: str = PAGE_CSP, status_code: int = 200, **context: object) -> HTMLResponse:
        context.setdefault("role_labels", ROLE_LABELS)
        context.setdefault("action_labels", ACTION_LABELS)
        html = templates.get_template(name).render(**context)
        headers = {**NOINDEX, "Content-Security-Policy": csp, "Cache-Control": "no-store"}
        return HTMLResponse(html, status_code=status_code, headers=headers)

    def state_of(request: Request) -> MailState:
        return request.app.state.mail

    async def member_now(request: Request, user: dict) -> bool:
        """Re-asks Telegram when the last check is old; a definite "no" switches the user off."""
        mail, now = state_of(request), request.app.state.clock()
        trusted = mail.config.skips_group_check(user["tg_id"])
        checked, ok_at = parse_time(user["checked_at"]), parse_time(user["member_ok_at"])
        if membership_state(trusted, checked, ok_at, now) == "ok":
            return True
        answer = await run_in_threadpool(mail.members, user["tg_id"])
        if answer.admin is None:
            return still_trusted(ok_at, now)
        mail.store.record_check(user["tg_id"], answer.admin, now)
        if not answer.admin:
            mail.store.audit(user["tg_id"], "member_lost", now, telegram=answer.via)
        return answer.admin

    async def viewer_of(request: Request) -> Viewer | None:
        mail = state_of(request)
        if not mail.config.enabled:
            return None
        now = request.app.state.clock()
        session = read_session(request.cookies.get(COOKIE), mail.key, now)
        if session is None or not mail.store.session_alive(session.sid, session.user_id, now):
            return None
        user = mail.store.user(session.user_id)
        if user is None or not await member_now(request, user):
            return None
        fresh = mail.store.user(session.user_id) or user
        return Viewer(session, fresh, csrf_token(mail.key, session), mail.store.unread())

    def login_page(
        request: Request, reason: str = "", status_code: int = 200, signed_out: bool = False,
    ) -> HTMLResponse:
        mail = state_of(request)
        return render(
            "mail_login.html", csp=LOGIN_CSP, status_code=status_code,
            bot=mail.config.bot_username if mail.config.enabled else "",
            problem=LOGIN_REASONS.get(reason, ""), signed_out=signed_out,
        )

    async def home(request: Request) -> Response:
        viewer = await viewer_of(request)
        if viewer is None:
            query = request.query_params
            return login_page(request, query.get("login", ""), signed_out=query.get("out") == "1")
        return render(
            "mail_home.html", viewer=viewer, inbox=state_of(request).store.inbox(),
            bot=state_of(request).config.bot_username,
        )

    async def login(request: Request) -> Response:
        """The widget sends the person here (data-auth-url) with its signed fields in the query."""
        mail, now = state_of(request), request.app.state.clock()
        if not mail.config.enabled:
            return login_page(request, "off", status_code=503)
        try:
            tg_user = verify_login(dict(request.query_params), mail.config.bot_token, now)
            if not mail.used.claim(request.query_params["hash"], now):
                raise LoginError("replayed")
        except LoginError as error:
            reason = str(error)
            # A bad signature can come from anyone, so it is not written: the journal stays
            # a record of real Telegram sign-ins, not of whatever is thrown at the URL.
            if reason != "bad_signature":
                raw_id = request.query_params.get("id", "")
                mail.store.audit(int(raw_id) if raw_id.isdigit() else 0, "login_failed", now, reason=reason)
            return login_page(request, reason, status_code=403)
        trusted = mail.config.skips_group_check(tg_user.id)
        answer = Membership(True, "exception list") if trusted else await run_in_threadpool(
            mail.members, tg_user.id
        )
        if not answer.admin:
            reason = "unavailable" if answer.admin is None else "not_member"
            mail.store.audit(tg_user.id, "login_failed", now, reason=reason, telegram=answer.via)
            return login_page(request, reason, status_code=503 if answer.admin is None else 403)
        mail.store.login(tg_user.id, tg_user.name, tg_user.username, mail.config.owner_id, now)
        mail.store.record_check(tg_user.id, True, now)
        sid = secrets.token_urlsafe(24)
        mail.store.open_session(sid, tg_user.id, now, now + SESSION_TTL)
        mail.store.audit(tg_user.id, "login", now, telegram=answer.via)
        response = RedirectResponse(f"{PREFIX}/", status_code=303)
        response.set_cookie(
            COOKIE, make_session(tg_user.id, sid, mail.key, now), max_age=int(SESSION_TTL.total_seconds()),
            path=PREFIX, secure=True, httponly=True, samesite="lax",
        )
        return response

    def guarded(
        handler: Callable[[Request, Viewer], Awaitable[Response]], owner_only: bool = False,
        needs: str = "",
    ) -> Callable[[Request], Awaitable[Response]]:
        """Signed-in member, and for POST also our own origin and the session's CSRF token."""
        async def endpoint(request: Request) -> Response:
            viewer = await viewer_of(request)
            if viewer is None:
                return RedirectResponse(f"{PREFIX}/", status_code=303)
            if (owner_only and not viewer.is_owner) or (needs and not viewer.can(needs)):
                return render("mail_denied.html", status_code=403, viewer=viewer)
            if request.method == "POST":
                form = await request.form()
                key = state_of(request).key
                if not same_origin(request.headers, request.url.netloc) or not csrf_ok(
                    key, viewer.session, str(form.get("csrf") or "")
                ):
                    return render("mail_denied.html", status_code=403, viewer=viewer)
            return await handler(request, viewer)

        return endpoint

    async def logout(request: Request, viewer: Viewer) -> Response:
        mail = state_of(request)
        mail.store.close_session(viewer.session.sid)
        mail.store.audit(viewer.user["tg_id"], "logout", request.app.state.clock())
        response = RedirectResponse(f"{PREFIX}/?out=1", status_code=303)
        response.delete_cookie(COOKIE, path=PREFIX, secure=True, httponly=True, samesite="lax")
        return response

    async def logout_page(request: Request, viewer: Viewer) -> Response:
        """A link-friendly way out: GET only asks, the POST with the CSRF token signs out."""
        return render("mail_logout.html", viewer=viewer)

    async def users_page(request: Request, viewer: Viewer) -> Response:
        users = state_of(request).store.users()
        return render(
            "mail_users.html", viewer=viewer, users=users, editable=EDITABLE_ROLES,
            saved=request.query_params.get("saved") == "1",
        )

    async def set_role(request: Request, viewer: Viewer) -> Response:
        mail, target = state_of(request), int(request.path_params["tg_id"])
        role = str((await request.form()).get("role") or "")
        if role not in EDITABLE_ROLES or not mail.store.set_role(target, role):
            return render("mail_denied.html", status_code=400, viewer=viewer)
        mail.store.audit(viewer.user["tg_id"], "role", request.app.state.clock(), user=target, role=role)
        return RedirectResponse(f"{PREFIX}/users?saved=1", status_code=303)

    async def journal_page(request: Request, viewer: Viewer) -> Response:
        store, kind = state_of(request).store, request.query_params.get("kind", "")
        entries = store.audit_log()
        names = {user["tg_id"]: user["name"] or user["username"] or "" for user in store.users()}
        lines = journal_lines(entries, store.inbox(), store.sent_by_drafts(drafts_in(entries)), names, kind)
        return render("mail_journal.html", viewer=viewer, lines=lines, kinds=KINDS, kind=kind)

    async def journal_entry(request: Request, viewer: Viewer) -> Response:
        """One entry, the link in the bot's notice: open to everyone who may send mass mail."""
        store = state_of(request).store
        entry = store.audit_entry(int(request.path_params["entry_id"]))
        if entry is None:
            return render("mail_denied.html", status_code=404, viewer=viewer)
        draft_id = entry["detail"].get("draft")
        sent = store.sent_of(int(draft_id)) if isinstance(draft_id, int) else []
        return render("mail_journal_entry.html", viewer=viewer, entry=entry, sent=sent)

    async def to_home(request: Request) -> Response:
        return RedirectResponse(f"{PREFIX}/", status_code=308)

    return [
        Route(f"{PREFIX}/", home, methods=["GET"]),
        Route(PREFIX, to_home, methods=["GET"]),
        Route(f"{PREFIX}/login", login, methods=["GET"]),
        Route(f"{PREFIX}/logout", guarded(logout_page), methods=["GET"]),
        Route(f"{PREFIX}/logout", guarded(logout), methods=["POST"]),
        Route(f"{PREFIX}/users", guarded(users_page, owner_only=True), methods=["GET"]),
        Route(f"{PREFIX}/users/{{tg_id:int}}/role", guarded(set_role, owner_only=True), methods=["POST"]),
        Route(f"{PREFIX}/journal", guarded(journal_page, owner_only=True), methods=["GET"]),
        Route(f"{PREFIX}/journal/{{entry_id:int}}", guarded(journal_entry, needs=SENDER), methods=["GET"]),
        *outbox_routes(render, guarded, state_of, templates),
        *inbox_routes(render, guarded, state_of),
    ]


def mail_state(
    config: MailConfig, store: MailStore, members: MemberCheck | None = None,
    sender: Sender | None = None, notifier: Notifier | None = None, inbound_secret: str | None = None,
) -> MailState:
    # `is None`, not `or`: an injected callable may be falsy (an empty list-like recorder in tests).
    return MailState(
        config, store,
        mail_auth.TelegramMembers(config) if members is None else members,
        UsedHashes(),
        resend_from_env() if sender is None else sender,
        TelegramNotifier(config.bot_token) if notifier is None else notifier,
        inbound_secret_from_env() if inbound_secret is None else inbound_secret,
    )
