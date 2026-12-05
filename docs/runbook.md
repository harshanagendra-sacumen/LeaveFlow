# LeaveFlow One-Host Service, Migration, Backup & Rollback Runbook

## 1. Roles, TLS & Runtime Secrets

- **Migration role (`MIGRATION_DATABASE_URL`)**: privileged schema owner (e.g. `lf_owner`). Used only during release migrations and `db/grants.sql`.
- **Application role (`DATABASE_URL`)**: restricted DML role (`lf_api`). Used by Uvicorn (`deploy/leaveflow-api.service`) and `python -m app.admin`.
- **PostgreSQL 17 requirement**: Persistent storage or managed PostgreSQL 17 instance with `btree_gist` extension support.
- **TLS for remote databases**: Append `sslmode=verify-full&sslrootcert=/etc/ssl/certs/ca-certificates.crt` (or provider CA path) to both `DATABASE_URL` and `MIGRATION_DATABASE_URL`.
- **Timezone (`APP_TIMEZONE`)**: IANA timezone used for edit and cancellation cutoffs (default `Asia/Kolkata`).

Example production environment file (`/etc/leaveflow/leaveflow.env`, mode `0600`):

```dotenv
DATABASE_URL=postgresql+psycopg://lf_api:<APP_PASSWORD>@<DB_HOST>:5432/leaveflow?sslmode=verify-full&sslrootcert=/etc/ssl/certs/ca-certificates.crt
APP_TIMEZONE=Asia/Kolkata
```

Keep `MIGRATION_DATABASE_URL` in the deployment operator's release environment rather than `/etc/leaveflow/leaveflow.env`.

---

## 2. Same-Origin Static + API Routing & Systemd Deployment

1. Build the production frontend into `frontend/dist` (`cd frontend && npm ci && npm run build`) and retain the previous `frontend/dist` + backend wheel/revision under a versioned release directory (e.g. `/opt/leaveflow/releases/<timestamp>`) before switching the `/opt/leaveflow/current` symlink.
2. Install the Nginx HTTPS reverse proxy ([nginx-leaveflow.conf](../deploy/nginx-leaveflow.conf)), which forwards `/v1/`, `/docs`, `/openapi.json`, and `/health/` to Uvicorn (`127.0.0.1:8000`) **before** the root `/` SPA `try_files` fallback.
   - For a single-process local rehearsal without Nginx, set `LEAVEFLOW_STATIC_DIR=/path/to/frontend/dist` on Uvicorn; `app/main.py` matches `/health/*`, `/docs`, `/openapi.json`, and `/v1/*` before the SPA fallback.
3. Install and start [leaveflow-api.service](../deploy/leaveflow-api.service):

   ```bash
   sudo cp deploy/leaveflow-api.service /etc/systemd/system/leaveflow-api.service
   sudo systemctl daemon-reload
   sudo systemctl enable --now leaveflow-api
   ```

---

## 3. Release Backup, Migration & Verification Sequence

1. **Back up and validate before upgrading**:

   ```bash
   BACKUP_FILE="/var/backups/leaveflow/pre-release-$(date -u +%Y%m%dT%H%M%SZ).dump"
   pg_dump "$RELEASE_MIGRATION_URL_LIBPQ" -Fc -f "$BACKUP_FILE"
   pg_restore --list "$BACKUP_FILE" >/dev/null
   ```

2. **Run Alembic once with the migration identity & apply runtime grants**:

   ```bash
   MIGRATION_DATABASE_URL="$RELEASE_MIGRATION_URL" uv run alembic upgrade head
   psql -v ON_ERROR_STOP=1 "$RELEASE_MIGRATION_URL_LIBPQ" < db/grants.sql
   ```

3. **Restart service and verify health + browser flows**:

   ```bash
   sudo systemctl restart leaveflow-api
   curl -fsS https://leaveflow.example.com/health/live
   curl -fsS https://leaveflow.example.com/health/ready
   ```

---

## 4. Rollback Procedure

1. **Application + Frontend rollback** (compatible with current schema):
   - Point `/opt/leaveflow/current` back to the previous release directory (retaining both its backend revision and `frontend/dist` assets), then run `sudo systemctl restart leaveflow-api` and `sudo systemctl reload nginx`.
2. **Database rollback** (when a release introduced an incompatible schema change):
   - Stop `leaveflow-api` (`sudo systemctl stop leaveflow-api`).
   - Either run the tested Alembic downgrade (`MIGRATION_DATABASE_URL="$RELEASE_MIGRATION_URL" uv run alembic downgrade <previous_rev>`) if non-destructive, **or** restore the validated pre-release `pg_dump` snapshot into a clean database and re-apply `db/grants.sql`.
   - Switch `/opt/leaveflow/current` to the previous backend/frontend release, start `leaveflow-api`, and verify `/health/ready` and a persisted balance/request read.

---

## 5. Local Docker Compose Backup & Restore Rehearsal

```bash
mkdir -p backups
docker compose exec -T db pg_dump -U lf_owner -d leaveflow_dev -Fc > backups/leaveflow-demo.dump
docker compose exec -T db createdb -U lf_owner leaveflow_restore_check
docker compose exec -T db pg_restore --exit-on-error -U lf_owner -d leaveflow_restore_check < backups/leaveflow-demo.dump
docker compose exec -T db psql -v ON_ERROR_STOP=1 -U lf_owner -d leaveflow_restore_check < db/grants.sql
docker compose exec -T db psql -U lf_owner -d leaveflow_restore_check -c 'SELECT version_num FROM alembic_version'
```

Keep `backups/` out of Git (`.gitignore` excludes `backups/`).
