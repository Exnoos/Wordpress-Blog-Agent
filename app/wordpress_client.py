"""WordPress REST API client."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import requests
from requests.auth import HTTPBasicAuth

from app.category_mapper import CategoryMapper
from app.html_sanitizer import sanitize_article_html

logger = logging.getLogger("wordpress-blog-agent")


@dataclass(frozen=True)
class CreatedPost:
    post_id: int
    title: str
    slug: str
    status: str
    link: str
    edit_link: str


class WordPressClient:
    def __init__(self, base_url: str, username: str, application_password: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_base = f"{self.base_url}/wp-json/wp/v2"
        self.auth = HTTPBasicAuth(username, application_password.replace(" ", ""))
        self._session = requests.Session()
        self._session.auth = self.auth
        self._session.headers.update({"Content-Type": "application/json"})

    def verify_api(self) -> None:
        # Reachability check without auth — invalid credentials must not mask API availability.
        response = requests.get(f"{self.api_base}/", timeout=30)
        response.raise_for_status()
        logger.info("WordPress REST API reachable: %s", self.api_base)

    def verify_auth(self) -> dict[str, Any]:
        response = self._session.get(f"{self.api_base}/users/me", timeout=30)
        if response.status_code == 401:
            detail = ""
            try:
                detail = response.json().get("message", "")
            except ValueError:
                pass
            raise PermissionError(
                "WordPress authentication failed. WORDPRESS_USERNAME must be your "
                "WordPress login name (not the Application Password label). "
                "Also verify WORDPRESS_APPLICATION_PASSWORD. "
                f"API response: {detail or response.text[:200]}"
            )
        response.raise_for_status()
        user = response.json()
        logger.info("WordPress authenticated as: %s (id=%s)", user.get("name"), user.get("id"))
        return user

    def fetch_categories(self) -> list[dict[str, Any]]:
        return self._paginate(f"{self.api_base}/categories", per_page=100)

    def fetch_tags(self) -> list[dict[str, Any]]:
        return self._paginate(f"{self.api_base}/tags", per_page=100)

    def create_draft_post(
        self,
        *,
        title: str,
        slug: str,
        content_html: str,
        excerpt: str,
        category_id: int,
        tag_ids: list[int],
        status: str = "draft",
        notes_for_editor: str = "",
        seo_title: str = "",
        seo_description: str = "",
    ) -> CreatedPost:
        if status != "draft":
            raise ValueError("Only draft posts are allowed in this agent")

        content_html = sanitize_article_html(content_html)

        editor_note_html = ""
        if notes_for_editor or seo_title or seo_description:
            editor_note_html = (
                "<!-- wordpress-blog-agent editor notes\n"
                f"seo_title: {seo_title}\n"
                f"seo_description: {seo_description}\n"
                f"notes: {notes_for_editor}\n"
                "-->"
            )

        payload = {
            "title": title,
            "slug": slug,
            "content": content_html + editor_note_html,
            "excerpt": excerpt,
            "status": status,
            "categories": [category_id],
            "tags": tag_ids,
        }

        response = self._session.post(f"{self.api_base}/posts", json=payload, timeout=60)
        if response.status_code >= 400:
            raise RuntimeError(
                f"WordPress post creation failed ({response.status_code}): {response.text[:500]}"
            )

        data = response.json()
        post_id = int(data["id"])
        edit_link = f"{self.base_url}/wp-admin/post.php?post={post_id}&action=edit"

        logger.info(
            "Created WordPress draft: id=%s title='%s' edit=%s",
            post_id,
            title,
            edit_link,
        )

        return CreatedPost(
            post_id=post_id,
            title=data.get("title", {}).get("rendered", title),
            slug=data.get("slug", slug),
            status=data.get("status", status),
            link=data.get("link", ""),
            edit_link=edit_link,
        )

    def find_draft_by_slug(self, slug: str) -> dict[str, Any] | None:
        response = self._session.get(
            f"{self.api_base}/posts",
            params={"slug": slug, "status": "draft"},
            timeout=30,
        )
        response.raise_for_status()
        posts = response.json()
        return posts[0] if posts else None

    def verify_draft_exists(self, post_id: int) -> dict[str, Any]:
        response = self._session.get(
            f"{self.api_base}/posts/{post_id}",
            params={"status": "draft"},
            timeout=30,
        )
        response.raise_for_status()
        data = response.json()
        if data.get("status") != "draft":
            raise RuntimeError(f"Post {post_id} exists but status is '{data.get('status')}'")
        return data

    def resolve_or_create_tags(self, tag_names: list[str]) -> list[int]:
        if not tag_names:
            return []

        existing = {t["name"].lower(): int(t["id"]) for t in self.fetch_tags()}
        tag_ids: list[int] = []

        for name in tag_names:
            normalized = name.strip()
            if not normalized:
                continue

            existing_id = existing.get(normalized.lower())
            if existing_id:
                tag_ids.append(existing_id)
                continue

            response = self._session.post(
                f"{self.api_base}/tags",
                json={"name": normalized},
                timeout=30,
            )
            if response.status_code == 400 and "term_exists" in response.text:
                refreshed = {t["name"].lower(): int(t["id"]) for t in self.fetch_tags()}
                existing_id = refreshed.get(normalized.lower())
                if existing_id:
                    tag_ids.append(existing_id)
                    continue

            response.raise_for_status()
            created = response.json()
            tag_id = int(created["id"])
            existing[normalized.lower()] = tag_id
            tag_ids.append(tag_id)
            logger.info("Created WordPress tag: %s (id=%s)", normalized, tag_id)

        return tag_ids

    def build_category_mapper(self) -> CategoryMapper:
        categories = self.fetch_categories()
        logger.info("Loaded %d WordPress categories", len(categories))
        return CategoryMapper(categories)

    def _paginate(self, url: str, per_page: int = 100) -> list[dict[str, Any]]:
        page = 1
        results: list[dict[str, Any]] = []

        while True:
            response = self._session.get(
                url,
                params={"per_page": per_page, "page": page},
                timeout=30,
            )
            response.raise_for_status()
            batch = response.json()
            if not batch:
                break
            results.extend(batch)
            total_pages = int(response.headers.get("X-WP-TotalPages", "1"))
            if page >= total_pages:
                break
            page += 1

        return results
