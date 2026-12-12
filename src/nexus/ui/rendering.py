"""Render Markdown while allowing only inert, local chat markup."""

from __future__ import annotations

import html

import bleach
import markdown

ALLOWED_TAGS = {
    "a",
    "blockquote",
    "br",
    "code",
    "del",
    "em",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "hr",
    "li",
    "ol",
    "p",
    "pre",
    "strong",
    "table",
    "tbody",
    "td",
    "th",
    "thead",
    "tr",
    "ul",
}
ALLOWED_ATTRIBUTES = {
    "a": ["href", "title"],
    "td": ["align"],
    "th": ["align"],
}


def render_safe_markdown(text: str) -> str:
    source = html.escape(text, quote=True)
    generated = markdown.markdown(source, extensions=["fenced_code", "tables", "nl2br"])
    return bleach.clean(
        generated,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        protocols={"http", "https"},
        strip=True,
        strip_comments=True,
    )
