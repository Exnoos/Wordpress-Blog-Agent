"""Google OAuth 2.0 credentials for Drive API (Desktop/Installed App flow)."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

logger = logging.getLogger("wordpress-blog-agent")

SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]


def _configure_desktop_redirect(flow: InstalledAppFlow) -> None:
    """Ensure the Desktop-app redirect URI is set for headless console auth."""
    if flow.redirect_uri:
        return

    client_config = flow.client_config.get("installed") or flow.client_config.get("web") or {}
    redirect_uris = client_config.get("redirect_uris") or []
    if redirect_uris:
        flow.redirect_uri = redirect_uris[0]
        return

    flow.redirect_uri = "http://localhost"


def _allow_localhost_redirect(flow: InstalledAppFlow) -> None:
    """Desktop OAuth uses http://localhost — oauthlib requires an explicit opt-in."""
    if flow.redirect_uri and flow.redirect_uri.startswith("http://"):
        os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"


def _run_console_flow(flow: InstalledAppFlow) -> Credentials:
    """Console-based OAuth for headless servers using a Desktop app client."""
    _configure_desktop_redirect(flow)
    _allow_localhost_redirect(flow)
    auth_url, _ = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
    )

    print(f"Please visit this URL to authorize access:\n\n{auth_url}\n")

    redirect_response = input(
        "After authorization, paste the full redirect URL from your browser "
        "(e.g. http://localhost/?code=...&scope=...): "
    ).strip()

    if not redirect_response:
        raise ValueError("No redirect URL provided")

    flow.fetch_token(authorization_response=redirect_response)
    if flow.credentials is None:
        raise RuntimeError("OAuth flow completed without credentials")
    return flow.credentials


def get_google_credentials(
    client_secrets_file: Path,
    token_file: Path,
    *,
    interactive: bool = True,
) -> Credentials:
    """Load, refresh, or obtain OAuth credentials for Google Drive API."""
    if not client_secrets_file.is_file():
        raise FileNotFoundError(
            f"Google OAuth client credentials not found: {client_secrets_file}"
        )

    creds: Credentials | None = None

    if token_file.is_file():
        creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)
        logger.info("Loaded Google OAuth token from %s", token_file)

    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        logger.info("Refreshing expired Google OAuth token")
        creds.refresh(Request())
        _save_credentials(creds, token_file)
        return creds

    if not interactive:
        raise RuntimeError(
            f"No valid Google OAuth token at {token_file}. "
            "Run the agent interactively once to complete authorization."
        )

    print()
    print("=" * 72)
    print("Google Drive OAuth — first-time authorization required")
    print("=" * 72)
    print()
    print("1. Open the authorization URL below in your local browser.")
    print("2. Sign in with your Google account and grant read-only Drive access.")
    print("3. After sign-in, copy the full redirect URL from the browser and paste it here.")
    print()

    flow = InstalledAppFlow.from_client_secrets_file(str(client_secrets_file), SCOPES)
    creds = _run_console_flow(flow)

    _save_credentials(creds, token_file)
    logger.info("Google OAuth authorization successful — token saved to %s", token_file)
    print()
    print(f"Token saved to: {token_file}")
    print("Future runs will use this token automatically.")
    print()
    return creds


def _save_credentials(creds: Credentials, token_file: Path) -> None:
    token_file.parent.mkdir(parents=True, exist_ok=True)
    token_file.write_text(creds.to_json(), encoding="utf-8")
