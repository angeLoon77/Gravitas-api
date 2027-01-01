# Gravitas API

Character sheet API (Flask + Postgres on Neon). Sheets and accounts are stored in the database; passwords are stored only as hashes.

## Files

| File | Role |
| --- | --- |
| `app.py` | sets up the server (configuration, security, CORS) and serves `frontend/`, if it exists |
| `api.py` | JSON routes under `/api/...` |
| `service.py` | rules for the site: validates, calculates, and builds what the UI needs |
| `attributes.py`, `inventory.py` | game rules |
| `storage.py`, `login.py`, `db.py` | sheets, accounts, and Postgres connection |

## Environment variables

| Name | Purpose |
| --- | --- |
| `DATABASE_URL` | Neon connection string. In the app, use the **pooled** one (host with `-pooler`) |
| `FICHA_SECRET_KEY` | key used to sign the cookie. Generate it with `python -c "import secrets; print(secrets.token_hex(32))"` |
| `FICHA_HTTPS=1` | in production: cookie over HTTPS only (and the app refuses to start without `FICHA_SECRET_KEY`) |
| `FICHA_ALLOWED_ORIGINS` | comma-separated URLs of the frontend hosted elsewhere (e.g., `https://gravitas.onrender.com`). Only these can call the API from a browser |
| `DB_POOL_MAX` | optional: maximum connections per worker (default 5) |

Tables are created automatically on the first database access.

## Login

`POST /api/register` and `POST /api/login` return `{"username": ..., "token": ...}`. A frontend hosted at another address sends the token on every request: `Authorization: Bearer <token>` (valid for 7 days). The session cookie still works for a site served from the same address as the API. The token is signed with `FICHA_SECRET_KEY`: changing the key logs everyone out.

## Login attempt limit

5 consecutive failed attempts on the SAME user block further logins for that user (even with the correct password) for up to 10 minutes: the API responds with `429`, including `retry_after` (seconds) in the body and in `Retry-After`. Entering the correct password resets the count. The limit is per user, not per IP, because behind Render's proxy the player's IP cannot be reliably determined. These values live in `login.py` (`MAX_FAILURES` and `FAILURE_WINDOW`). Registration does not have a limit yet.