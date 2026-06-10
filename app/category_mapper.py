"""Map OpenAI category names to WordPress category IDs."""

from __future__ import annotations

from app.config import ALLOWED_CATEGORIES

CATEGORY_NAME_TO_SLUG = {
    "AI Tools": "ai-tools",
    "AI Knowledge": "ai-knowledge",
    "News": "news",
    "Projects": "projects",
    "Tutorials": "tutorials",
    "Use Cases": "use-cases",
}


class CategoryMapper:
    def __init__(self, wp_categories: list[dict]) -> None:
        self._by_name = {c["name"]: c for c in wp_categories}
        self._by_slug = {c["slug"]: c for c in wp_categories}

    @property
    def available_names(self) -> list[str]:
        return sorted(self._by_name.keys())

    def resolve_category_id(self, category_name: str) -> int:
        normalized = category_name.strip()
        if normalized not in ALLOWED_CATEGORIES:
            raise ValueError(
                f"Category '{category_name}' is not allowed. "
                f"Allowed: {sorted(ALLOWED_CATEGORIES)}"
            )

        if normalized in self._by_name:
            return int(self._by_name[normalized]["id"])

        slug = CATEGORY_NAME_TO_SLUG.get(normalized)
        if slug and slug in self._by_slug:
            return int(self._by_slug[slug]["id"])

        raise ValueError(
            f"WordPress category '{category_name}' does not exist. "
            "Please create it in WordPress or confirm whether the agent should create it."
        )
