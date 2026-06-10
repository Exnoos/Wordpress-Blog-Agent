# WordPress Blog Agent

A secure AI-powered publishing assistant that transforms Google Docs or DOCX files into WordPress draft posts using OpenAI.

Workflow:

```text
Google Drive (read-only) -> OpenAI -> WordPress Draft
```

The public repository is a generic template and implementation. It does not include secrets, OAuth tokens, runtime state, private infrastructure details, or a public web server.

## Features

- Reads Google Docs and DOCX files from one Google Drive folder with the `drive.readonly` OAuth scope.
- Uses OpenAI to transform source documents into structured WordPress-ready article content.
- Creates WordPress posts with status `draft` only.
- Never auto-publishes content.
- Exposes no ports and runs as a background polling worker.
- Sanitizes generated HTML with `bleach` before sending it to WordPress.
- Uses content hashes for idempotency so unchanged files are not processed repeatedly.
- Stores pending state before draft creation and recovers safely after crashes.
- Tracks failed files with retry metadata.
- Redacts common secret patterns in logs.
- Limits source size with `MAX_SOURCE_CHARS`.

## Security Principles

- Keep `.env` local and uncommitted.
- Keep Google OAuth credentials and tokens in `credentials/`, which must never be committed.
- Use a dedicated least-privilege WordPress user and an Application Password.
- Keep WordPress output as drafts for human review.
- Use Google Drive read-only access.
- Run the Docker container as a non-root user.
- Do not expose ports from the container.

## Architecture

```text
Google Drive folder
        |
        v
app/drive_client.py -> app/doc_parser.py
        |
        v
app/ai_processor.py
        |
        v
app/html_sanitizer.py
        |
        v
app/category_mapper.py + app/wordpress_client.py
        |
        v
WordPress REST API -> draft post
```

State and logs are written under `data/` at runtime. Credentials are mounted from `credentials/`.

## Requirements

- Docker and Docker Compose
- OpenAI API key
- Google Cloud project with Google Drive API enabled
- Google OAuth Desktop App client JSON
- WordPress site with REST API enabled
- WordPress user allowed to create draft posts
- WordPress Application Password for that user

## Environment Variables

Copy `.env.example` to `.env` and provide local values:

```env
OPENAI_API_KEY=
GOOGLE_DRIVE_FOLDER_ID=
GOOGLE_OAUTH_CLIENT_FILE=/app/credentials/google-oauth-client.json
GOOGLE_OAUTH_TOKEN_FILE=/app/credentials/google-token.json

WORDPRESS_BASE_URL=https://example.com
WORDPRESS_USERNAME=
WORDPRESS_APPLICATION_PASSWORD=

DEFAULT_POST_STATUS=draft
POLL_INTERVAL_SECONDS=300
OPENAI_MODEL=gpt-4.1-mini
DRY_RUN=false
MAX_SOURCE_CHARS=30000
```

`DEFAULT_POST_STATUS` must remain `draft`. The application also enforces draft-only post creation in code.

## Google OAuth Setup

1. Open [Google Cloud Console](https://console.cloud.google.com/).
2. Create or select a project.
3. Enable the Google Drive API.
4. Configure the OAuth consent screen.
5. Create an OAuth Client ID with application type `Desktop app`.
6. Download the JSON file.
7. Save it locally as `credentials/google-oauth-client.json`.

The agent uses:

```text
https://www.googleapis.com/auth/drive.readonly
```

It does not move, edit, or delete files in Google Drive.

## WordPress Application Password Setup

1. In WordPress Admin, open `Users -> Profile`.
2. Find `Application Passwords`.
3. Create a new password for this agent.
4. Store the generated value in `.env` as `WORDPRESS_APPLICATION_PASSWORD`.

Use a dedicated Editor user or a custom limited role that can create and edit posts. Avoid using a shared administrator account.

## Installation

```bash
git clone https://github.com/OWNER/REPOSITORY.git wordpress-blog-agent
cd wordpress-blog-agent
cp .env.example .env
mkdir -p credentials data
```

Edit `.env`, then place your Google OAuth client JSON at:

```text
credentials/google-oauth-client.json
```

Build the container:

```bash
docker compose build
```

## First-Time Google Authorization

Run the OAuth authorization flow once:

```bash
docker compose run --rm -it wordpress-blog-agent python -m app.main --authorize-google
```

The agent prints an authorization URL. Open it in a browser, sign in with the Google account that can read the Drive folder, then paste the redirect URL back into the terminal. The token is saved as `credentials/google-token.json`.

## Configuration Check

Validate configuration and API connectivity:

```bash
docker compose run --rm wordpress-blog-agent python -m app.main --check-config
```

This checks the WordPress REST API, optional WordPress authentication, Google OAuth file paths, Drive folder ID, and OpenAI key presence. It does not process documents.

## Dry Run

Process one poll cycle without creating WordPress posts:

```bash
docker compose run --rm wordpress-blog-agent python -m app.main --once --dry-run
```

Dry run still reads from Google Drive and calls OpenAI. It does not create WordPress drafts.

## One-Time Production Run

Run one real processing cycle:

```bash
docker compose run --rm wordpress-blog-agent python -m app.main --once
```

Successful files create WordPress drafts only.

## Background Service Start

Start the polling worker:

```bash
docker compose up -d
```

Stop it:

```bash
docker compose down
```

Restart it:

```bash
docker compose restart wordpress-blog-agent
```

## Logs

View container logs:

```bash
docker compose logs -f wordpress-blog-agent
```

View the persisted runtime log:

```bash
tail -f data/agent.log
```

Secrets are redacted from log messages when they match common key, token, password, secret, authorization, or bearer-token patterns.

## Retry Failed Files

Failed file metadata is stored in `data/failed_files.json`.

After fixing the cause of a failure, retry failed files:

```bash
docker compose run --rm wordpress-blog-agent python -m app.main --retry-failed
```

Retry without creating drafts:

```bash
docker compose run --rm wordpress-blog-agent python -m app.main --retry-failed --dry-run
```

## State And Idempotency

Processed file metadata is stored in `data/processed_files.json`. Each record includes the Google Drive file ID, modified time, source content SHA-256 hash, detected category, model used, and WordPress draft ID when applicable.

If a file is unchanged, the agent skips it. If a file changes, the new content hash allows the agent to process the new revision and create a new draft.

## Crash Recovery

Before creating a WordPress draft, the agent writes a pending record containing the source hash and planned slug. If the process crashes during draft creation, the next run checks the pending record and attempts to recover an existing draft by post ID or slug before creating anything new.

This protects against duplicate drafts after interrupted runs.

## HTML Sanitization

Generated article HTML is sanitized before upload. Allowed tags are limited to safe blog markup such as headings, paragraphs, lists, emphasis, blockquotes, and links. Unsafe tags and attributes such as scripts, iframes, inline event handlers, and `javascript:` URLs are removed.

## What Is Intentionally Not Included

- No `.env` file
- No `credentials/` directory contents
- No Google OAuth token
- No Google OAuth client JSON
- No runtime `data/` files
- No logs
- No cache folders
- No virtual environment
- No public web server
- No exposed ports
- No auto-publishing workflow

## Roadmap

- Optional image extraction and media upload.
- Optional custom category mapping configuration.
- More structured templates for different article types.
- Test suite and sample fixtures.
- Optional notification hooks after draft creation.

## License

MIT. See [LICENSE](LICENSE).
