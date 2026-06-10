"""OpenAI article transformation."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from openai import OpenAI

from app.config import ALLOWED_CATEGORIES

logger = logging.getLogger("wordpress-blog-agent")

SYSTEM_PROMPT = """You are an experienced technology editor.

Your task is to transform raw text from Google Docs or Word documents into a professional WordPress blog article.

Rules:
- Preserve the original meaning and intent.
- Do not invent facts.
- If the source is unclear, write cautiously and document uncertainties in notes_for_editor.
- Use a clear, practical, human editorial style.
- Avoid clickbait, filler, and generic marketing language.
- Format content_html as clean WordPress HTML using <h2>, <h3>, <p>, <ul>, <li>, <strong>, <em>, and <blockquote> where useful.
- Do not include <h1> in content_html because the title is sent separately.
- slug must be URL-friendly, lowercase, hyphenated, and ASCII.
- excerpt must be 1-2 sentences and no more than 280 characters.
- seo_title and seo_description should be useful for search engines without clickbait.
- language must identify the article language.
- confidence must be a number between 0 and 1 indicating confidence in the transformation and categorization.
- notes_for_editor must include concise notes for the human editor, such as SEO concerns, unclear claims, or missing context.

Categories, choose exactly one primary category:
- AI Tools: specific tools, apps, platforms, SaaS, agents, and assistant products
- AI Knowledge: concepts, architectures, trends, and background explainers
- News: releases, market updates, announcements, and current developments
- Projects: projects, labs, prototypes, experiments, and build logs
- Tutorials: step-by-step guides, how-tos, and walkthroughs
- Use Cases: practical scenarios, business cases, and applied AI or automation

If multiple categories fit, choose the best primary category and use tags for additional themes.

Reply only as a valid JSON object with these fields:
title, slug, excerpt, content_html, category, tags, seo_title, seo_description, language, confidence, notes_for_editor
"""


@dataclass(frozen=True)
class ProcessedArticle:
    title: str
    slug: str
    excerpt: str
    content_html: str
    category: str
    tags: list[str]
    seo_title: str
    seo_description: str
    language: str
    confidence: float
    notes_for_editor: str
    model_used: str


class AIProcessor:
    def __init__(self, api_key: str, model: str) -> None:
        self._client = OpenAI(api_key=api_key)
        self._model = model

    def process(self, source_title: str, source_text: str) -> ProcessedArticle:
        user_prompt = (
            f"Source title: {source_title}\n\n"
            f"Source text:\n{source_text}\n\n"
            f"Allowed categories: {', '.join(sorted(ALLOWED_CATEGORIES))}"
        )

        logger.info("Sending document '%s' to OpenAI model %s", source_title, self._model)

        request_kwargs: dict = {
            "model": self._model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }
        # gpt-5 / o-series only support the default temperature (1).
        if not (self._model.startswith("gpt-5") or self._model.startswith("o")):
            request_kwargs["temperature"] = 0.4

        response = self._client.chat.completions.create(**request_kwargs)

        content = response.choices[0].message.content or "{}"
        data = json.loads(content)
        article = self._validate(data)

        logger.info(
            "OpenAI result for '%s': category=%s, confidence=%.2f",
            article.title,
            article.category,
            article.confidence,
        )
        return article

    def _validate(self, data: dict[str, Any]) -> ProcessedArticle:
        required = [
            "title",
            "slug",
            "excerpt",
            "content_html",
            "category",
            "tags",
            "seo_title",
            "seo_description",
            "language",
            "confidence",
            "notes_for_editor",
        ]
        missing = [field for field in required if field not in data]
        if missing:
            raise ValueError(f"OpenAI response missing fields: {missing}")

        category = str(data["category"]).strip()
        if category not in ALLOWED_CATEGORIES:
            raise ValueError(f"OpenAI returned invalid category: {category}")

        tags = data["tags"]
        if not isinstance(tags, list):
            raise ValueError("OpenAI tags must be a list")

        confidence = float(data["confidence"])
        if confidence < 0 or confidence > 1:
            raise ValueError("OpenAI confidence must be between 0 and 1")

        return ProcessedArticle(
            title=str(data["title"]).strip(),
            slug=str(data["slug"]).strip(),
            excerpt=str(data["excerpt"]).strip(),
            content_html=str(data["content_html"]).strip(),
            category=category,
            tags=[str(tag).strip() for tag in tags if str(tag).strip()],
            seo_title=str(data["seo_title"]).strip(),
            seo_description=str(data["seo_description"]).strip(),
            language=str(data["language"]).strip(),
            confidence=confidence,
            notes_for_editor=str(data["notes_for_editor"]).strip(),
            model_used=self._model,
        )
