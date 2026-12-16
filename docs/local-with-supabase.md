# InvTrack: local application with Supabase Cloud (no Docker, no hosting)

InvTrack runs **on this computer only**. The data and product photos live in Supabase Cloud, so
stopping, restarting or rebooting the computer never loses them. Nothing is deployed to a
hosting service.

```
 Browser ──▶ http://localhost:5173   Vite dev server (React web app)
                └─ /api/*  forwarded to ──▶ http://127.0.0.1:8000   FastAPI (native Python)
                                               ├─ Supabase PostgreSQL  (session pooler, TLS)
                                               └─ Supabase Storage     (private bucket, server key)
```

| Part | Where |
|---|---|
| Web app | `frontend/`, Vite dev server on `localhost:5173` |
| API | `backend/`, `uvicorn` on `127.0.0.1:8000` (not reachable from other computers) |
| Database | Supabase project `rcwmhxmzbfcqgesstcjd`, schema `invtrack`, Alembic revision `0013` |
| Product photos | Supabase Storage, private bucket `product-media` (`products/<key>.jpg`, `-thumb.jpg`) |
| Settings and secrets | `backend/.env` only (git-ignored) |

## Start and stop

From the project folder (`InvTrack-`), double-click or run in a terminal:

| | |
|---|---|
| Start | `start-invtrack.cmd` (or `powershell -File start-invtrack.ps1`; add `-NoBrowser` to not open the browser) |
| Stop | `stop-invtrack.cmd` (or `powershell -File stop-invtrack.ps1`) |

* **Start** checks that ports 8000 and 5173 are free (it never stops another program to free
  them), starts the API, waits until `/readyz` reports the database as connected, starts the web
  app, checks that the web app reaches the API, then opens `http://localhost:5173`. It never
  runs database migrations and never changes data. If anything fails it stops what it started
  and shows the last log lines.
* **Stop** stops only the two processes Start recorded (checked by process id **and** start
  time), never another program on the same ports.
* Logs: `%LOCALAPPDATA%\InvTrack\run\` (`api-*.log`, `web-*.log`). Process record:
  `%LOCALAPPDATA%\InvTrack\run\processes.json`.

First time on a computer: `cd backend; python -m uv sync` and `cd frontend; npm ci`.

## Configuration (`backend/.env`)

| Variable | Value |
|---|---|
| `DATABASE_URL` | Supabase **session pooler**: `postgresql+psycopg://postgres.<ref>:<password>@aws-1-<region>.pooler.supabase.com:5432/postgres?sslmode=require` |
| `MEDIA_STORAGE` | `supabase` |
| `SUPABASE_URL` | `https://<ref>.supabase.co` |
| `SUPABASE_SERVICE_ROLE_KEY` | the project's **secret** key (`sb_secret_...`): server only |
| `SUPABASE_STORAGE_BUCKET` | `product-media` |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | `3` / `2` (the pooler allows a limited number of connections) |
| `APP_ENV` | `development` (plain `http://localhost`; the sign-in cookie is then not marked Secure) |
| `CORS_ORIGINS` | `http://localhost:5173` (the browser only talks to the Vite address; `/api` is same-origin) |

Notes:

* Use `postgresql+psycopg://` (the installed driver). The URL shown in the Supabase dashboard
  starts with `postgresql://`; change only that prefix.
* The previous local database URL is kept in `backend/.env` as the comment
  `# LOCAL_DATABASE_URL_BACKUP=...`, and the complete previous file as
  `backend/.env.backup-2026-12-15-before-supabase` (git-ignored).
* `frontend/.env.local` (optional) holds only public values: `VITE_API_BASE_URL=/api/v1` and
  `DEV_API_PROXY_TARGET=http://127.0.0.1:8000`. Never put a key or password there: `VITE_*`
  values are embedded in the browser code.

## Security

* Secrets exist only in `backend/.env` (git-ignored; `.gitignore` covers `.env` and `.env.*`).
  No Supabase key, URL or password is in the web app's code or build.
* The browser never talks to Supabase. Photos are served by the API (`GET /products/{id}/image`)
  after sign-in and the normal permission check; the bucket is private (no public links), and
  requests to it without the server key are refused.
* The `invtrack` schema is closed to Supabase's public API roles (`anon`, `authenticated`);
  every application table has row-level security on, with no policies.
* The API listens on `127.0.0.1` only. Camera barcode scanning works at `http://localhost`
  (browsers treat localhost as secure); it does not work from another device over plain http.

## Database migrations (manual only)

`MIGRATION_DATABASE_URL` is empty, so Alembic uses `DATABASE_URL`, which is now **the Supabase
database with the real data**. Migrations are never run by the start script. When a new
migration is added:

```
cd backend
python -m uv run alembic current                             # expect 0013
python -m uv run alembic upgrade head --sql > upgrade.sql    # review first
# take a backup (pg_dump of schema invtrack), then, with the owner's approval:
python -m uv run alembic upgrade head
```

## Tests

The test suites never use `backend/.env` or Supabase. Backend tests need a local *test*
PostgreSQL given by `TEST_DATABASE_URL`, from the environment or from the git-ignored
`backend/.env.test` (there is no built-in default). On this computer that is the native
PostgreSQL 17 on `127.0.0.1:5433`: Windows service `postgresql-x64-17`, started manually,
database `invtrack_test`. The suite refuses any other database unless it is declared
disposable (`INVTRACK_TEST_DB_DISPOSABLE=<host>/<database>`, e.g. a separate Supabase project
used only for tests).

```
cd backend;  python -m uv run pytest -q
cd frontend; npm run check        # tsc, oxlint, vitest, build
```

## Migration record (2026-12-15)

1. Backup of the Docker database (`invtrack-db-1`, revision 0011, 601 rows in 53 tables) and of
   the 8 photo files: `Desktop\Invtrack\backups\2026-12-15\` with `SHA256SUMS.txt`. The backup
   was restored into a scratch database and compared identical before use.
2. Restored into Supabase in one transaction (`pg_restore --no-owner --no-privileges
   --exit-on-error --single-transaction`, never `--clean`); compared identical with
   `backend/scripts/compare_databases.py` (row counts, byte-order content checksums,
   columns, constraints, indexes, triggers, functions, RLS, sequence, revision).
3. Alembic `0011 -> 0013` applied on Supabase (additive: new nullable columns, the empty
   `price_decisions` table, RLS on five tables). All 601 original rows unchanged.
4. Private bucket `product-media` created (5 MiB limit, `image/jpeg` only); the 8 photos copied
   with `python -m app.cli storage-copy` and verified by download + SHA-256.
5. The old Docker web and API containers (`invtrack-web-1`, `invtrack-api-1`) were stopped so
   the old database receives no new data.

6. 2026-12-16: before the Docker setup was removed, Supabase was verified read-only. All 53
   tables of the Docker database had the same row counts in Supabase; the only difference was
   `auth_sessions`, which held sign-ins made after the migration. All 8 photo files were
   byte-identical. The InvTrack Docker containers, volumes, network, images and Docker files
   were then removed by the owner's decision, without a backup.

## No rollback to Docker

The old Docker application and its databases no longer exist (removed 2026-12-16), so there is
no rollback path to them. Supabase is the only copy of the live data. The files in
`Desktop\Invtrack\backups\2026-12-15\` (the pre-migration dump and photos) are kept.
`backend/.env` still has the comment `# LOCAL_DATABASE_URL_BACKUP=...`, and
`backend/.env.backup-2026-12-15-before-supabase` holds the previous file. Both point to the
removed Docker database and are no longer usable.
