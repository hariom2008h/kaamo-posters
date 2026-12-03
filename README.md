# kaamo-posters

Standalone service that makes Hindi WhatsApp-status posters (1080x1920) from a person's photo. Colours come from the photo. Templates are images plus one JSON file (no code).

- Public page `/`: no sign-in, admin-approved templates only.
- Admin `/admin`: login with `ADMIN_CODE`; upload/enable templates, create API keys, set limits.
- API `/v1/*` for apps (Kaamo) with an API key: see `docs/kaamo-integration/`.
- Storage: Postgres (Neon) only; input photos deleted after rendering.

## Run
```
pip install -r requirements.txt
ADMIN_CODE=choose-a-long-secret uvicorn src.server:app
```
Without `DATABASE_URL` it uses SQLite in /tmp (dev only). On Render set the env vars in `render.yaml`.

## Tests
`python -m pytest tests` (the golden-image test depends on the installed font renderer and may drift slightly on other machines).

Legal: `web/privacy.html` is a draft with placeholders; have it reviewed before launch.
