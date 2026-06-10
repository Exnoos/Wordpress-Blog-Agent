"""Persistent state for processed and failed Google Drive files."""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any


class ProcessDecision(str, Enum):
    SKIP = "skip"
    PROCESS = "process"
    PROCESS_REVISION = "process_revision"
    RECOVER_PENDING = "recover_pending"


@dataclass(frozen=True)
class ProcessCheckResult:
    decision: ProcessDecision
    reason: str
    existing_record: dict[str, Any] | None = None


class StateStore:
    def __init__(self, processed_path: Path, failed_path: Path) -> None:
        self.processed_path = processed_path
        self.failed_path = failed_path
        self._lock = threading.Lock()
        self._ensure_files()

    def _ensure_files(self) -> None:
        for path in (self.processed_path, self.failed_path):
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                path.write_text("[]\n", encoding="utf-8")

    def _read_list(self, path: Path) -> list[dict[str, Any]]:
        try:
            data = json.loads(path.read_text(encoding="utf-8") or "[]")
            return data if isinstance(data, list) else []
        except json.JSONDecodeError:
            return []

    def _write_list(self, path: Path, items: list[dict[str, Any]]) -> None:
        path.write_text(
            json.dumps(items, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    def _records_for_file(self, items: list[dict[str, Any]], file_id: str) -> list[dict[str, Any]]:
        return [i for i in items if i.get("google_drive_file_id") == file_id]

    def get_latest_processed(self, file_id: str) -> dict[str, Any] | None:
        with self._lock:
            records = self._records_for_file(self._read_list(self.processed_path), file_id)
            return records[-1] if records else None

    def find_completed_by_hash(self, file_id: str, content_hash: str) -> dict[str, Any] | None:
        with self._lock:
            for record in self._records_for_file(self._read_list(self.processed_path), file_id):
                if (
                    record.get("source_content_sha256") == content_hash
                    and record.get("status") == "draft_created"
                    and record.get("wordpress_post_id")
                ):
                    return record
            return None

    def find_pending_by_hash(self, file_id: str, content_hash: str) -> dict[str, Any] | None:
        with self._lock:
            for record in self._records_for_file(self._read_list(self.processed_path), file_id):
                if (
                    record.get("source_content_sha256") == content_hash
                    and record.get("status") == "pending"
                ):
                    return record
            return None

    def check_should_process(
        self,
        file_id: str,
        modified_time: str,
        content_hash: str,
    ) -> ProcessCheckResult:
        completed = self.find_completed_by_hash(file_id, content_hash)
        if completed:
            return ProcessCheckResult(
                decision=ProcessDecision.SKIP,
                reason="already processed with identical content hash",
                existing_record=completed,
            )

        pending = self.find_pending_by_hash(file_id, content_hash)
        if pending:
            return ProcessCheckResult(
                decision=ProcessDecision.RECOVER_PENDING,
                reason="pending record found — recovering from possible crash",
                existing_record=pending,
            )

        latest = self.get_latest_processed(file_id)
        if latest:
            latest_hash = latest.get("source_content_sha256")
            if latest_hash and latest_hash != content_hash:
                return ProcessCheckResult(
                    decision=ProcessDecision.PROCESS_REVISION,
                    reason="file content changed since last processing",
                    existing_record=latest,
                )
            if not latest_hash and latest.get("status") == "draft_created":
                if latest.get("google_drive_modified_time") == modified_time:
                    return ProcessCheckResult(
                        decision=ProcessDecision.SKIP,
                        reason="legacy processed record with unchanged modified time",
                        existing_record=latest,
                    )
                return ProcessCheckResult(
                    decision=ProcessDecision.PROCESS_REVISION,
                    reason="legacy record but modified time changed",
                    existing_record=latest,
                )

        return ProcessCheckResult(
            decision=ProcessDecision.PROCESS,
            reason="new file",
            existing_record=None,
        )

    def is_failed(self, file_id: str) -> bool:
        with self._lock:
            items = self._read_list(self.failed_path)
            return any(item.get("google_drive_file_id") == file_id for item in items)

    def get_failed_record(self, file_id: str) -> dict[str, Any] | None:
        with self._lock:
            for item in self._read_list(self.failed_path):
                if item.get("google_drive_file_id") == file_id:
                    return item
            return None

    def mark_pending(self, record: dict[str, Any]) -> None:
        with self._lock:
            items = self._read_list(self.processed_path)
            record = {**record, "status": "pending"}
            record.setdefault("processed_at", datetime.now(timezone.utc).isoformat())
            items.append(record)
            self._write_list(self.processed_path, items)

    def mark_processed(self, record: dict[str, Any]) -> None:
        with self._lock:
            items = self._read_list(self.processed_path)
            file_id = record.get("google_drive_file_id")
            content_hash = record.get("source_content_sha256")

            updated = False
            for index, item in enumerate(items):
                if (
                    item.get("google_drive_file_id") == file_id
                    and item.get("source_content_sha256") == content_hash
                    and item.get("status") == "pending"
                ):
                    items[index] = {**item, **record, "status": "draft_created"}
                    updated = True
                    break

            if not updated:
                record = {**record, "status": "draft_created"}
                record.setdefault("processed_at", datetime.now(timezone.utc).isoformat())
                items.append(record)

            self._write_list(self.processed_path, items)

    def mark_failed(
        self,
        record: dict[str, Any],
        *,
        error: str,
        error_type: str,
    ) -> None:
        with self._lock:
            items = self._read_list(self.failed_path)
            file_id = record.get("google_drive_file_id")
            now = datetime.now(timezone.utc).isoformat()

            existing = next(
                (i for i in items if i.get("google_drive_file_id") == file_id),
                None,
            )
            retry_count = int(existing.get("retry_count", 0)) + 1 if existing else 1

            new_record = {
                **(existing or {}),
                **record,
                "retry_count": retry_count,
                "last_failed_at": now,
                "last_error": error,
                "error_type": error_type,
                "failed_at": existing.get("failed_at", now) if existing else now,
            }

            items = [i for i in items if i.get("google_drive_file_id") != file_id]
            items.append(new_record)
            self._write_list(self.failed_path, items)

    def remove_failed(self, file_id: str) -> bool:
        with self._lock:
            items = self._read_list(self.failed_path)
            new_items = [i for i in items if i.get("google_drive_file_id") != file_id]
            if len(new_items) == len(items):
                return False
            self._write_list(self.failed_path, new_items)
            return True

    def list_failed(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._read_list(self.failed_path)

    def list_processed_ids(self) -> set[str]:
        with self._lock:
            items = self._read_list(self.processed_path)
            return {
                str(i.get("google_drive_file_id"))
                for i in items
                if i.get("google_drive_file_id")
            }
