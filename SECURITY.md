# Security Policy

This project is designed as a private worker that reads source documents from Google Drive, transforms them with OpenAI, and creates WordPress draft posts only.

It does not expose a web server, does not publish posts, and should not contain secrets in the public repository.

## Secrets And Local Files

Never commit:

- `.env`
- `credentials/`
- `data/`
- `google-token.json`
- `google-oauth-client.json`
- `agent.log`
- `processed_files.json`
- `failed_files.json`
- local cache folders
- virtual environments

Keep `.env.example` committed with placeholders only.

## Recommended File Permissions

On the host, restrict access to local configuration and credentials:

```bash
chmod 600 .env
chmod 700 credentials
chmod 600 credentials/google-oauth-client.json
chmod 600 credentials/google-token.json
chmod 750 data
```

The Docker image runs as `appuser` with UID/GID `1000`. Mounted `data/` and `credentials/` paths must be readable as needed, and `data/` must be writable by the container user.

If you use host ownership controls:

```bash
chown -R 1000:1000 data credentials
```

## Rotate The OpenAI API Key

1. Create a new key in the [OpenAI API Keys Console](https://platform.openai.com/api-keys).
2. Update `.env` with the new `OPENAI_API_KEY`.
3. Restart the worker:

```bash
docker compose restart wordpress-blog-agent
```

4. Revoke the old OpenAI API key.
5. Check recent logs for accidental exposure:

```bash
docker compose logs --tail=100 wordpress-blog-agent
grep -i "sk-" data/agent.log
```

No real key value should appear.

## Rotate The WordPress Application Password

1. In WordPress Admin, open `Users -> Profile -> Application Passwords`.
2. Revoke the old password for this agent.
3. Generate a new Application Password.
4. Update `.env` with the new `WORDPRESS_APPLICATION_PASSWORD`.
5. Validate the configuration:

```bash
docker compose run --rm wordpress-blog-agent python -m app.main --check-config
```

6. Restart the worker:

```bash
docker compose restart wordpress-blog-agent
```

Use a dedicated WordPress user with the least privilege required to create and edit draft posts.

## Revoke The Google OAuth Token

Remove the local token:

```bash
rm credentials/google-token.json
```

Re-run authorization:

```bash
docker compose run --rm -it wordpress-blog-agent python -m app.main --authorize-google
```

To fully revoke access, open your Google Account security settings, remove access for the OAuth app, and optionally delete or disable the OAuth client in Google Cloud Console.

## Docker Security

- The container runs as a non-root user.
- `docker-compose.yml` exposes no ports.
- Runtime state is mounted under `data/`.
- Credentials are mounted under `credentials/`.
- The image is based on `python:3.12-slim`.

Do not add port mappings unless you intentionally build a separate web interface. This project is a background worker.

## HTML Sanitization

AI-generated HTML is sanitized with `bleach` before it is sent to WordPress.

Allowed tags are limited to safe article markup:

```text
h2, h3, p, ul, ol, li, strong, em, blockquote, a
```

Allowed link protocols:

```text
http, https, mailto
```

Unsafe tags, inline event handlers, styles, iframes, scripts, and `javascript:` URLs are removed.

## Draft-Only Enforcement

The agent is intended to create WordPress drafts for human review. `DEFAULT_POST_STATUS` should remain `draft`, and the WordPress client rejects any attempt to create a post with a non-draft status.

There is no auto-publish path in this project.

## Google Drive Read-Only Access

The OAuth scope is:

```text
https://www.googleapis.com/auth/drive.readonly
```

The agent reads supported documents from the configured folder. It does not move, edit, delete, or write Google Drive files.

## Incident Response Basics

If a secret is exposed:

1. Revoke or rotate the exposed secret immediately.
2. Remove the secret from local files, logs, and any remote systems where it appeared.
3. Inspect Git history if the secret may have been committed.
4. Force-push only if you fully understand the impact on collaborators; otherwise coordinate a history cleanup plan.
5. Review WordPress drafts and delete unexpected drafts.
6. Review `data/processed_files.json`, `data/failed_files.json`, and `data/agent.log` for the affected time window.

If an OAuth token is exposed, delete `credentials/google-token.json` and revoke the app's access from the Google account.
