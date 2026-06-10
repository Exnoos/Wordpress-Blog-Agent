"""Configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
CREDENTIALS_DIR = BASE_DIR / "credentials"

load_dotenv(BASE_DIR / ".env")

ALLOWED_CATEGORIES = frozenset(
    {"AI Tools", "AI Knowledge", "News", "Projects", "Tutorials", "Use Cases"}
)

SUPPORTED_MIME_TYPES = frozenset(
    {
        "application/vnd.google-apps.document",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
)


@dataclass(frozen=True)
class Config:
    openai_api_key: str
    google_drive_folder_id: str
    google_oauth_client_file: Path
    google_oauth_token_file: Path
    wordpress_base_url: str
    wordpress_username: str
    wordpress_application_password: str
    default_post_status: str
    poll_interval_seconds: int
    openai_model: str
    dry_run: bool
    max_source_chars: int
    data_dir: Path
    processed_files_path: Path
    failed_files_path: Path
    log_file_path: Path


def _require(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f"Missing required environment variable: {name}")
    return value


def _optional_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, str(default)).strip().lower()
    return raw in {"1", "true", "yes", "on"}


def load_config(*, require_secrets: bool = True) -> Config:
    """Load configuration. Set require_secrets=False for dry config checks."""
    if require_secrets:
        openai_key = _require("OPENAI_API_KEY")
        folder_id = _require("GOOGLE_DRIVE_FOLDER_ID")
        oauth_client_path = Path(_require("GOOGLE_OAUTH_CLIENT_FILE"))
        oauth_token_path = Path(_require("GOOGLE_OAUTH_TOKEN_FILE"))
        wp_user = _require("WORDPRESS_USERNAME")
        wp_pass = _require("WORDPRESS_APPLICATION_PASSWORD")
    else:
        openai_key = os.getenv("OPENAI_API_KEY", "").strip()
        folder_id = os.getenv("GOOGLE_DRIVE_FOLDER_ID", "").strip()
        oauth_client_path = Path(
            os.getenv(
                "GOOGLE_OAUTH_CLIENT_FILE",
                str(CREDENTIALS_DIR / "google-oauth-client.json"),
            )
        )
        oauth_token_path = Path(
            os.getenv(
                "GOOGLE_OAUTH_TOKEN_FILE",
                str(CREDENTIALS_DIR / "google-token.json"),
            )
        )
        wp_user = os.getenv("WORDPRESS_USERNAME", "").strip()
        wp_pass = os.getenv("WORDPRESS_APPLICATION_PASSWORD", "").strip()

    return Config(
        openai_api_key=openai_key,
        google_drive_folder_id=folder_id,
        google_oauth_client_file=oauth_client_path,
        google_oauth_token_file=oauth_token_path,
        wordpress_base_url=os.getenv("WORDPRESS_BASE_URL", "https://example.com").rstrip(
            "/"
        ),
        wordpress_username=wp_user,
        wordpress_application_password=wp_pass,
        default_post_status=os.getenv("DEFAULT_POST_STATUS", "draft").strip().lower(),
        poll_interval_seconds=int(os.getenv("POLL_INTERVAL_SECONDS", "300")),
        openai_model=os.getenv("OPENAI_MODEL", "gpt-4.1-mini").strip(),
        dry_run=_optional_bool("DRY_RUN", False),
        max_source_chars=int(os.getenv("MAX_SOURCE_CHARS", "30000")),
        data_dir=DATA_DIR,
        processed_files_path=DATA_DIR / "processed_files.json",
        failed_files_path=DATA_DIR / "failed_files.json",
        log_file_path=DATA_DIR / "agent.log",
    )


def config_summary(config: Config) -> dict:
    """Startup-safe configuration summary without secrets."""
    return {
        "wordpress_base_url": config.wordpress_base_url,
        "wordpress_username": config.wordpress_username or "(not set)",
        "google_drive_folder_id": config.google_drive_folder_id or "(not set)",
        "google_oauth_client_file": str(config.google_oauth_client_file),
        "google_oauth_client_exists": config.google_oauth_client_file.is_file(),
        "google_oauth_token_file": str(config.google_oauth_token_file),
        "google_oauth_token_exists": config.google_oauth_token_file.is_file(),
        "default_post_status": config.default_post_status,
        "poll_interval_seconds": config.poll_interval_seconds,
        "openai_model": config.openai_model,
        "dry_run": config.dry_run,
        "max_source_chars": config.max_source_chars,
        "openai_api_key_set": bool(config.openai_api_key),
        "wordpress_password_set": bool(config.wordpress_application_password),
    }
