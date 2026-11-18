"""Convert Teams Graph HTML bodies to readable plain text."""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

_BLOCK_BREAK_TAGS = frozenset(
    {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "hr"}
)


class _TeamsHtmlToText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._chunks: list[str] = []
        self._pending_break = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        if tag in _BLOCK_BREAK_TAGS:
            self._pending_break = True

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if tag in _BLOCK_BREAK_TAGS:
            self._pending_break = True

    def handle_data(self, data: str) -> None:
        if self._pending_break and self._chunks and not self._chunks[-1].endswith("\n"):
            self._chunks.append("\n")
        self._pending_break = False
        if data:
            self._chunks.append(data)

    def get_text(self) -> str:
        text = "".join(self._chunks)
        text = html.unescape(text)
        text = re.sub(r"[ \t\f\v]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()


def body_to_plaintext(*, content: str | None, content_type: str | None) -> str:
    if not content:
        return ""
    if (content_type or "").casefold() == "html":
        parser = _TeamsHtmlToText()
        try:
            parser.feed(content)
            parser.close()
            return parser.get_text()
        except Exception:
            return html.unescape(_strip_tags_fallback(content))
    return content


def _strip_tags_fallback(content: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", content, flags=re.IGNORECASE)
    text = re.sub(r"</p>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text)