"""Google Drive API client for folder monitoring and file download."""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

from app.config import SUPPORTED_MIME_TYPES
from app.google_oauth import get_google_credentials

logger = logging.getLogger("exnoos-blog-agent")


@dataclass(frozen=True)
class DriveFile:
    file_id: str
    name: str
    mime_type: str
    modified_time: str


class DriveClient:
    def __init__(
        self,
        oauth_client_file: Path,
        oauth_token_file: Path,
        folder_id: str,
        *,
        interactive: bool = True,
    ) -> None:
        credentials = get_google_credentials(
            oauth_client_file,
            oauth_token_file,
            interactive=interactive,
        )
        self._service = build("drive", "v3", credentials=credentials, cache_discovery=False)
        self.folder_id = folder_id

    def list_supported_files(self) -> list[DriveFile]:
        query = (
            f"'{self.folder_id}' in parents and trashed = false and ("
            "mimeType = 'application/vnd.google-apps.document' or "
            "mimeType = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'"
            ")"
        )

        files: list[DriveFile] = []
        page_token: str | None = None

        while True:
            response: dict[str, Any] = (
                self._service.files()
                .list(
                    q=query,
                    fields="nextPageToken, files(id, name, mimeType, modifiedTime)",
                    pageSize=100,
                    pageToken=page_token,
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                )
                .execute()
            )

            for item in response.get("files", []):
                mime_type = item.get("mimeType", "")
                if mime_type not in SUPPORTED_MIME_TYPES:
                    logger.info("Skipping unsupported file: %s (%s)", item.get("name"), mime_type)
                    continue
                files.append(
                    DriveFile(
                        file_id=item["id"],
                        name=item.get("name", "untitled"),
                        mime_type=mime_type,
                        modified_time=item.get("modifiedTime", ""),
                    )
                )

            page_token = response.get("nextPageToken")
            if not page_token:
                break

        return files

    def download_docx_bytes(self, drive_file: DriveFile) -> bytes:
        if drive_file.mime_type == "application/vnd.google-apps.document":
            request = self._service.files().export_media(
                fileId=drive_file.file_id,
                mimeType="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        else:
            request = self._service.files().get_media(fileId=drive_file.file_id)

        buffer = io.BytesIO()
        downloader = MediaIoBaseDownload(buffer, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()

        return buffer.getvalue()
