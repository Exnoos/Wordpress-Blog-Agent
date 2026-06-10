"""Sanitize AI-generated HTML before sending to WordPress."""

from __future__ import annotations

import logging

import bleach

logger = logging.getLogger("wordpress-blog-agent")

ALLOWED_TAGS = frozenset(
    {"h2", "h3", "p", "ul", "ol", "li", "strong", "em", "blockquote", "a"}
)
ALLOWED_ATTRIBUTES = {"a": ["href"]}
ALLOWED_PROTOCOLS = frozenset({"http", "https", "mailto"})


def sanitize_article_html(html: str) -> str:
    """Remove unsafe tags/attributes; allow only safe blog markup."""
    original_len = len(html)
    cleaned = bleach.clean(
        html,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        protocols=ALLOWED_PROTOCOLS,
        strip=True,
    )

    if len(cleaned) != original_len:
        logger.info(
            "HTML sanitized: removed unsafe content (%d -> %d chars)",
            original_len,
            len(cleaned),
        )

    return cleaned
