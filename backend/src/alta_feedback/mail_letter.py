"""An incoming letter made readable with working links: its HTML part through a strict allowlist, or
its text part with bare URLs turned into links.

Links must open: admins confirm addresses from letters (Facebook «Confirm now», PP-2237). Every link
opens in a new tab with noopener, so the sender's page never gets a handle on the mail section.
The allowlist is stdlib html.parser for the same reason as `richtext`: a new dependency touches
pyproject.toml and uv.lock.
"""

import html
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from alta_feedback.richtext import DROP_CONTENT, INVISIBLE

ALLOWED = frozenset({
    "a", "p", "br", "b", "strong", "i", "em", "ul", "ol", "li", "table", "thead", "tbody", "tr", "td", "th",
    "h1", "h2", "h3", "h4", "img",
})
VOID = frozenset({"br", "img"})
EMPTY_DROPPED = frozenset({"input", "link", "meta", "base"})
DROPPED_HERE = DROP_CONTENT | {"form", "button"} | EMPTY_DROPPED
LINK_ATTRS = 'target="_blank" rel="noopener noreferrer nofollow"'
LINK_SCHEMES = frozenset({"http", "https", "mailto"})
# A URL in plain text ends before whitespace, quotes and angle brackets; trailing punctuation is the
# sentence's, not the link's.
URL_IN_TEXT = re.compile(r"https?://[^\s<>\"']+")
TRAILING = ".,;:!?)]}»"


def safe_url(raw: str | None, schemes: frozenset[str]) -> str | None:
    """A URL with one of the schemes; javascript:, data:, relative and hidden characters give None."""
    url = (raw or "").strip()
    if not url or any(c.isspace() or ord(c) < 0x20 or ord(c) in INVISIBLE for c in url):
        return None
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in schemes or (scheme != "mailto" and not parts.netloc):
        return None
    return url


def link(url: str, label: str) -> str:
    return f'<a href="{html.escape(url, quote=True)}" {LINK_ATTRS}>{label}</a>'


class LetterCleaner(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.stack: list[str] = []
        self.dropping: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.dropping or tag in DROPPED_HERE:
            # Nested same-name tags must be counted, or the first closing one would end the drop early.
            if tag not in EMPTY_DROPPED and (not self.dropping or tag == self.dropping[-1]):
                self.dropping.append(tag)
            return
        if tag not in ALLOWED:
            return
        found = dict(attrs)
        if tag == "img":
            src = safe_url(found.get("src"), frozenset({"https"}))
            if src is not None:
                alt = html.escape(found.get("alt") or "", quote=True)
                self.out.append(f'<img src="{html.escape(src, quote=True)}" alt="{alt}">')
            return
        if tag in VOID:
            self.out.append(f"<{tag}>")
            return
        if tag == "a":
            href = safe_url(found.get("href"), LINK_SCHEMES)
            self.out.append(f'<a href="{html.escape(href, quote=True)}" {LINK_ATTRS}>' if href else "<a>")
        else:
            self.out.append(f"<{tag}>")
        self.stack.append(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in DROPPED_HERE or self.dropping:
            return
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if self.dropping:
            if tag == self.dropping[-1]:
                self.dropping.pop()
            return
        if tag not in self.stack:
            return
        while self.stack:
            open_tag = self.stack.pop()
            self.out.append(f"</{open_tag}>")
            if open_tag == tag:
                return

    def handle_data(self, data: str) -> None:
        if not self.dropping:
            self.out.append(html.escape(data.replace("\x00", ""), quote=False))

    def result(self) -> str:
        self.close()
        while self.stack:
            self.out.append(f"</{self.stack.pop()}>")
        return "".join(self.out).strip()


def clean_letter_html(raw: str) -> str:
    """Sender's HTML -> HTML of the allowed tags; no scripts, styles, handlers, frames or forms."""
    cleaner = LetterCleaner()
    cleaner.feed(raw or "")
    return cleaner.result()


def linkify_text(text: str) -> str:
    """Plain text -> escaped HTML where every http(s) URL is a link."""
    out: list[str] = []
    last = 0
    for match in URL_IN_TEXT.finditer(text or ""):
        url = match.group(0).rstrip(TRAILING)
        end = match.start() + len(url)
        out.append(html.escape(text[last:match.start()], quote=False))
        target = safe_url(url, frozenset({"http", "https"}))
        out.append(link(target, html.escape(url, quote=False)) if target else html.escape(url, quote=False))
        last = end
    out.append(html.escape((text or "")[last:], quote=False))
    return "".join(out)


LETTER_STYLE = (
    "body{margin:0;padding:20px;font:16px/1.6 system-ui,sans-serif;color:#1d1d1b;overflow-wrap:anywhere}"
    "a{color:#1f5fbf}img{max-width:100%;height:auto}table{border-collapse:collapse;max-width:100%}"
)


def letter_document(raw_html: str) -> str:
    """Frame document for the letter's HTML part; empty when nothing is left after cleaning."""
    body = clean_letter_html(raw_html)
    if not body:
        return ""
    return f'<!doctype html><meta charset="utf-8"><style>{LETTER_STYLE}</style><body>{body}</body>'
