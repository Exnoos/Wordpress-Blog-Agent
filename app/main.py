"""Main entry point for the WordPress Blog Agent."""

from __future__ import annotations

import argparse
import sys
import time
import traceback
from datetime import datetime, timezone

import requests

from app.ai_processor import AIProcessor
from app.config import config_summary, load_config
from app.content_hash import sha256_hex
from app.doc_parser import parse_docx_bytes
from app.drive_client import DriveClient, DriveFile
from app.google_oauth import get_google_credentials
from app.logger import setup_logger
from app.state_store import ProcessDecision, StateStore
from app.wordpress_client import WordPressClient


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="WordPress Blog Agent")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single poll cycle and exit",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Process files but do not create WordPress posts",
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="Retry files listed in data/failed_files.json",
    )
    parser.add_argument(
        "--check-config",
        action="store_true",
        help="Validate configuration and API connectivity without processing files",
    )
    parser.add_argument(
        "--authorize-google",
        action="store_true",
        help="Run the Google OAuth console flow and save google-token.json",
    )
    return parser.parse_args()


def classify_error(exc: Exception) -> str:
    if isinstance(exc, ValueError):
        return "validation"
    if isinstance(exc, PermissionError):
        return "auth"
    if isinstance(exc, requests.RequestException):
        return "api"
    return "unknown"


def build_clients(config, *, dry_run: bool):
    logger = setup_logger(config.log_file_path)
    state = StateStore(config.processed_files_path, config.failed_files_path)

    drive = DriveClient(
        config.google_oauth_client_file,
        config.google_oauth_token_file,
        config.google_drive_folder_id,
    )
    ai = AIProcessor(config.openai_api_key, config.openai_model)
    wp = WordPressClient(
        config.wordpress_base_url,
        config.wordpress_username,
        config.wordpress_application_password,
    )

    category_mapper = None
    if not dry_run:
        wp.verify_api()
        wp.verify_auth()
        category_mapper = wp.build_category_mapper()

    return logger, state, drive, ai, wp, category_mapper


def _build_processed_record(
    drive_file: DriveFile,
    *,
    source_title: str,
    content_hash: str,
    article,
    created_post_id: int | None = None,
    created_edit_link: str = "",
) -> dict:
    record = {
        "google_drive_file_id": drive_file.file_id,
        "google_drive_file_name": drive_file.name,
        "google_drive_mime_type": drive_file.mime_type,
        "google_drive_modified_time": drive_file.modified_time,
        "source_content_sha256": content_hash,
        "source_title": source_title,
        "processed_at": datetime.now(timezone.utc).isoformat(),
        "detected_category": article.category,
        "openai_model_used": article.model_used,
    }
    if created_post_id is not None:
        record["wordpress_post_id"] = created_post_id
        record["wordpress_post_link"] = created_edit_link
    return record


def _recover_pending_draft(
    pending_record: dict,
    *,
    wp: WordPressClient,
    slug: str,
    logger,
) -> int | None:
    post_id = pending_record.get("wordpress_post_id")
    if post_id:
        verified = wp.verify_draft_exists(int(post_id))
        logger.info(
            "Recovered existing draft from pending record: id=%s status=%s",
            post_id,
            verified.get("status"),
        )
        return int(post_id)

    existing = wp.find_draft_by_slug(slug)
    if existing:
        post_id = int(existing["id"])
        logger.info(
            "Recovered existing draft by slug '%s': id=%s",
            slug,
            post_id,
        )
        return post_id

    return None


def process_file(
    drive_file: DriveFile,
    *,
    drive: DriveClient,
    ai: AIProcessor,
    wp: WordPressClient,
    category_mapper,
    state: StateStore,
    config,
    logger,
    dry_run: bool,
) -> None:
    docx_bytes = drive.download_docx_bytes(drive_file)
    parsed = parse_docx_bytes(docx_bytes, fallback_title=drive_file.name)
    content_hash = sha256_hex(parsed.raw_text)

    if len(parsed.raw_text) > config.max_source_chars:
        raise ValueError(
            f"Document exceeds MAX_SOURCE_CHARS ({config.max_source_chars}): "
            f"{len(parsed.raw_text)} characters"
        )

    check_result = state.check_should_process(
        drive_file.file_id,
        drive_file.modified_time,
        content_hash,
    )

    if check_result.decision == ProcessDecision.SKIP:
        existing = check_result.existing_record or {}
        logger.info(
            "Skipping unchanged file: %s (id=%s, hash=%s, wp_id=%s) — %s",
            drive_file.name,
            drive_file.file_id,
            content_hash[:12],
            existing.get("wordpress_post_id"),
            check_result.reason,
        )
        return

    if check_result.decision == ProcessDecision.PROCESS_REVISION:
        previous = check_result.existing_record or {}
        logger.info(
            "New revision detected for %s (id=%s): previous_hash=%s previous_wp_id=%s",
            drive_file.name,
            drive_file.file_id,
            previous.get("source_content_sha256", "(legacy)"),
            previous.get("wordpress_post_id"),
        )
    else:
        logger.info(
            "Processing file: %s (id=%s, mime=%s, modified=%s)",
            drive_file.name,
            drive_file.file_id,
            drive_file.mime_type,
            drive_file.modified_time,
        )

    article = None
    if check_result.decision == ProcessDecision.RECOVER_PENDING and not dry_run:
        pending = check_result.existing_record or {}
        logger.info(
            "Recovering pending file after possible crash: %s (id=%s)",
            drive_file.name,
            drive_file.file_id,
        )
        planned_slug = pending.get("planned_slug", "")
        if planned_slug:
            recovered_id = _recover_pending_draft(
                pending, wp=wp, slug=planned_slug, logger=logger
            )
            if recovered_id:
                state.mark_processed(
                    _build_processed_record(
                        drive_file,
                        source_title=parsed.title,
                        content_hash=content_hash,
                        article=_RecoveredArticlePlaceholder(pending),
                        created_post_id=recovered_id,
                        created_edit_link=(
                            f"{config.wordpress_base_url}/wp-admin/post.php?"
                            f"post={recovered_id}&action=edit"
                        ),
                    )
                )
                logger.info(
                    "Recovered and marked processed: %s (id=%s, wp_id=%s)",
                    drive_file.name,
                    drive_file.file_id,
                    recovered_id,
                )
                return

    if article is None:
        article = ai.process(parsed.title, parsed.structured_text)

    if check_result.decision == ProcessDecision.RECOVER_PENDING and not dry_run:
        recovered_id = _recover_pending_draft(
            check_result.existing_record or {},
            wp=wp,
            slug=article.slug,
            logger=logger,
        )
        if recovered_id:
            state.mark_processed(
                _build_processed_record(
                    drive_file,
                    source_title=parsed.title,
                    content_hash=content_hash,
                    article=article,
                    created_post_id=recovered_id,
                    created_edit_link=(
                        f"{config.wordpress_base_url}/wp-admin/post.php?"
                        f"post={recovered_id}&action=edit"
                    ),
                )
            )
            logger.info(
                "Recovered draft by slug after AI run: %s (wp_id=%s)",
                drive_file.name,
                recovered_id,
            )
            return

    if dry_run:
        logger.info(
            "[DRY RUN] Would create draft: title='%s' category=%s slug=%s tags=%s hash=%s",
            article.title,
            article.category,
            article.slug,
            article.tags,
            content_hash[:12],
        )
        return

    state.mark_pending(
        _build_processed_record(
            drive_file,
            source_title=parsed.title,
            content_hash=content_hash,
            article=article,
        )
        | {"planned_slug": article.slug}
    )

    category_id = category_mapper.resolve_category_id(article.category)
    tag_ids = wp.resolve_or_create_tags(article.tags)

    created = wp.create_draft_post(
        title=article.title,
        slug=article.slug,
        content_html=article.content_html,
        excerpt=article.excerpt,
        category_id=category_id,
        tag_ids=tag_ids,
        status=config.default_post_status,
        notes_for_editor=article.notes_for_editor,
        seo_title=article.seo_title,
        seo_description=article.seo_description,
    )

    verified = wp.verify_draft_exists(created.post_id)
    logger.info(
        "Verified draft exists: id=%s status=%s link=%s",
        created.post_id,
        verified.get("status"),
        created.edit_link,
    )

    state.mark_processed(
        _build_processed_record(
            drive_file,
            source_title=parsed.title,
            content_hash=content_hash,
            article=article,
            created_post_id=created.post_id,
            created_edit_link=created.edit_link,
        )
    )
    logger.info(
        "Successfully processed: %s (id=%s, hash=%s, wp_id=%s)",
        drive_file.name,
        drive_file.file_id,
        content_hash[:12],
        created.post_id,
    )


class _RecoveredArticlePlaceholder:
    """Minimal stand-in when recovering a pending record without re-running OpenAI."""

    def __init__(self, pending: dict) -> None:
        self.category = pending.get("detected_category", "")
        self.model_used = pending.get("openai_model_used", "")


def handle_failure(
    drive_file: DriveFile | None,
    file_id: str,
    file_name: str,
    mime_type: str,
    exc: Exception,
    state: StateStore,
    logger,
) -> None:
    error_type = classify_error(exc)
    error_message = str(exc)
    logger.error(
        "Failed to process %s (%s) [%s]: %s",
        file_name,
        file_id,
        error_type,
        error_message,
    )
    state.mark_failed(
        {
            "google_drive_file_id": file_id,
            "google_drive_file_name": file_name,
            "google_drive_mime_type": mime_type,
        },
        error=error_message,
        error_type=error_type,
    )


def run_poll_cycle(
    *,
    drive: DriveClient,
    ai: AIProcessor,
    wp: WordPressClient,
    category_mapper,
    state: StateStore,
    config,
    logger,
    dry_run: bool,
    retry_failed: bool = False,
) -> None:
    files = drive.list_supported_files()
    logger.info("Found %d supported file(s) in Google Drive folder", len(files))

    failed_ids = {item["google_drive_file_id"] for item in state.list_failed()}
    files_by_id = {f.file_id: f for f in files}

    if retry_failed:
        target_ids = failed_ids
        logger.info("Retry mode: attempting %d failed file(s)", len(target_ids))
    else:
        target_ids = None

    for drive_file in files:
        if target_ids is not None:
            if drive_file.file_id not in target_ids:
                continue
            failed_record = state.get_failed_record(drive_file.file_id)
            retry_count = int((failed_record or {}).get("retry_count", 0))
            logger.info(
                "Retrying failed file: %s (id=%s, retry_count=%d, last_error=%s)",
                drive_file.name,
                drive_file.file_id,
                retry_count,
                (failed_record or {}).get("last_error", ""),
            )
        else:
            if state.is_failed(drive_file.file_id):
                failed_record = state.get_failed_record(drive_file.file_id)
                logger.info(
                    "Skipping previously failed file: %s (retry_count=%d, use --retry-failed)",
                    drive_file.name,
                    int((failed_record or {}).get("retry_count", 0)),
                )
                continue

        try:
            process_file(
                drive_file,
                drive=drive,
                ai=ai,
                wp=wp,
                category_mapper=category_mapper,
                state=state,
                config=config,
                logger=logger,
                dry_run=dry_run,
            )
            if retry_failed:
                state.remove_failed(drive_file.file_id)
                logger.info("Removed %s from failed list after successful retry", drive_file.name)
        except Exception as exc:  # noqa: BLE001 - isolate per-file failures
            handle_failure(
                drive_file,
                drive_file.file_id,
                drive_file.name,
                drive_file.mime_type,
                exc,
                state,
                logger,
            )
            logger.debug(traceback.format_exc())

    if retry_failed:
        missing = failed_ids - set(files_by_id.keys())
        for file_id in missing:
            logger.warning(
                "Failed file id=%s is no longer present in the monitored folder",
                file_id,
            )


def run_authorize_google(config, logger) -> int:
    if not config.google_oauth_client_file.is_file():
        logger.error(
            "Google OAuth client file missing: %s",
            config.google_oauth_client_file,
        )
        return 1

    try:
        get_google_credentials(
            config.google_oauth_client_file,
            config.google_oauth_token_file,
            interactive=True,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("Google OAuth authorization failed: %s", exc)
        return 1

    logger.info("Google OAuth authorization complete")
    return 0


def run_check_config(config, logger) -> int:
    summary = config_summary(config)
    logger.info("Configuration summary: %s", summary)

    wp = WordPressClient(
        config.wordpress_base_url,
        config.wordpress_username,
        config.wordpress_application_password,
    )
    wp.verify_api()

    if config.wordpress_username and config.wordpress_application_password:
        try:
            user = wp.verify_auth()
        except PermissionError as exc:
            logger.error("%s", exc)
            return 1
        categories = wp.fetch_categories()
        logger.info(
            "WordPress categories: %s",
            [f"{c['name']} (id={c['id']}, slug={c['slug']})" for c in categories],
        )
        roles = user.get("roles", [])
        logger.info("Authenticated WordPress user roles: %s", roles)
        if "administrator" in roles:
            logger.warning(
                "WordPress user has Administrator role — prefer a dedicated Editor "
                "or custom limited role for least privilege"
            )
    else:
        logger.warning(
            "WordPress credentials not configured — skipping auth and category fetch"
        )

    if not config.google_oauth_client_file.is_file():
        logger.error(
            "Google OAuth client file missing: %s",
            config.google_oauth_client_file,
        )
        return 1

    if not config.google_oauth_token_file.is_file():
        logger.warning(
            "Google OAuth token not found yet: %s — run the agent interactively once "
            "to complete browser authorization",
            config.google_oauth_token_file,
        )

    if not config.google_drive_folder_id:
        logger.error("GOOGLE_DRIVE_FOLDER_ID is not set")
        return 1

    if not config.openai_api_key:
        logger.error("OPENAI_API_KEY is not set")
        return 1

    return 0


def main() -> int:
    args = parse_args()
    dry_run = args.dry_run

    require_secrets = not (args.check_config or args.authorize_google)

    try:
        config = load_config(require_secrets=require_secrets)
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    dry_run = args.dry_run or config.dry_run

    logger = setup_logger(config.log_file_path)
    logger.info("Starting wordpress-blog-agent")
    logger.info("Startup configuration: %s", config_summary(config))

    if args.authorize_google:
        return run_authorize_google(config, logger)

    if args.check_config:
        return run_check_config(config, logger)

    try:
        logger, state, drive, ai, wp, category_mapper = build_clients(config, dry_run=dry_run)
    except Exception as exc:  # noqa: BLE001
        logger.error("Startup failed: %s", exc)
        return 1

    if args.retry_failed:
        run_poll_cycle(
            drive=drive,
            ai=ai,
            wp=wp,
            category_mapper=category_mapper,
            state=state,
            config=config,
            logger=logger,
            dry_run=dry_run,
            retry_failed=True,
        )
        return 0

    if args.once or dry_run:
        run_poll_cycle(
            drive=drive,
            ai=ai,
            wp=wp,
            category_mapper=category_mapper,
            state=state,
            config=config,
            logger=logger,
            dry_run=dry_run,
        )
        return 0

    logger.info("Entering polling loop (interval=%ss)", config.poll_interval_seconds)
    while True:
        try:
            run_poll_cycle(
                drive=drive,
                ai=ai,
                wp=wp,
                category_mapper=category_mapper,
                state=state,
                config=config,
                logger=logger,
                dry_run=dry_run,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("Poll cycle failed: %s", exc)
            logger.debug(traceback.format_exc())
        time.sleep(config.poll_interval_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
