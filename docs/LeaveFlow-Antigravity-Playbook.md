# LeaveFlow • Backend-first Antigravity playbook with PostgreSQL

**Phase approval rule.** Work through the ten numbered phases in this playbook. Complete, test and verify every deliverable for the current phase, then stop and give Harsha the review package: changed files, commands run, actual results, any open issues, and the phase completion checklist. Start the next phase only after Harsha reviews the result and explicitly approves the completed phase. Passing tests, accepting an Antigravity implementation plan, or approving a code diff does not authorize the next phase. If Harsha requests changes, keep them in the current phase, rerun the checks and resubmit. After Phase 10, hand over the final release for review.

**Build sequence.** Phases 1–7 deliver an independently runnable leave management API. Phase 8 starts the first browser screen. Phase 9 completes the employee, manager and HR workflows. Phase 10 verifies and releases the integrated application.

**First milestone.** Mira has five annual leave days. She submits 15–19 January 2027, which includes a weekend and a fictional company holiday on Monday the 18th. The API returns two working days, leaves the request pending and shows five days remaining. Her direct manager approves. The balance becomes three. A simultaneous duplicate approval must leave it at three.

## Start in Antigravity

1. Open a dedicated LeaveFlow repository in the Antigravity IDE. Start from your existing checkout if you have one. For a new Ubuntu project, create the folder with the commands below. Save this file inside it as `docs/LeaveFlow-Antigravity-Playbook.md`.
2. Open the Agent side panel. Use `/plan` with the Phase 1 prompt. Inspect the implementation plan, comment on anything outside the phase, and proceed with the agreed work. Use the next phase prompt only after Harsha explicitly approves the previous phase. A new conversation can pick up the work from the playbook, repository and previous test results.
3. Use a project-specific workspace rule to carry the backend-first instruction across conversations. The IDE's Rules controls are under **Agent side panel → … → Customizations → Rules → + Workspace**. The rule below can also live in the repository's `AGENTS.md`. If that file already exists, merge the applicable instructions.
4. Keep Antigravity as your editor and primary development environment. The hackathon also expects actual Claude Code use for planning, coding, tests and refactoring. Start the configured Claude Code CLI with `claude` from a terminal in this same repository. Give it selected, bounded tasks in the phases below. Finish and inspect one editing session before another tool edits the same files. Document only work you actually performed.
5. At the end of each phase, verify every deliverable and report actual results for review. Wait for Harsha’s explicit approval before starting the next phase. UI development requires a passing Phase 7 acceptance record and Harsha’s Phase 7 approval.

```bash
# Only for a new project
mkdir -p ~/Projects/leaveflow/docs
cd ~/Projects/leaveflow
git init
```

**Initialize a new Python project in Phase 1.** From the repository root, Antigravity can run the following setup. In an existing Python project, update its dependency manifest and preserve the lockfile history.

```bash
uv init --bare --python 3.12
uv python install 3.12
uv python pin 3.12
uv add "fastapi>=0.115,<1" "pydantic>=2,<3" uvicorn "sqlalchemy>=2,<3" "psycopg[binary]>=3,<4" alembic
uv add --dev pytest httpx
docker compose version
```

### Workspace rule to paste once

```text
This repository is LeaveFlow. Read docs/LeaveFlow-Antigravity-Playbook.md and inspect the existing code before making changes. Work on the phase named in my prompt. Keep Phase 1–7 work within the Python backend, database, API, integrations, automated tests, and API documentation. Complete, test and verify only the current phase. Submit its changed files, checks and actual results, then wait for Harsha to explicitly approve that phase before starting the next. Revisions and retests remain in the same phase. Use exactly Phases 1–10. Frontend work begins only after Harsha reviews and approves a passing Phase 7.

Use Python 3.12, FastAPI, Pydantic v2, PostgreSQL 17, SQLAlchemy 2.x, Psycopg 3, Alembic, uv and pytest. Run database integration and concurrency tests on real PostgreSQL. Use the migration identity for schema changes and the application identity for API traffic. Use one transaction for a leave decision and any balance change. Resolve the authenticated actor and their authority on the server. Use fictional records and runtime configuration. Business decisions belong in the backend.

For each phase, give the affected files, implement the scoped change, run its tests, and report the exact commands, actual results, and any checks you could not run. Preserve existing user changes. Record Claude Code usage only when I actually use that CLI.
```

## Architecture and technologies

Use one FastAPI service and a PostgreSQL database shared by authorized API workers. The command-line migration process has a dedicated database role. The API and seed/token commands use the application data access layer. For Phases 1–7, Swagger UI, curl and pytest are the clients. The later web app uses the same versioned HTTP endpoints. A request to change leave status passes through authorization and a transaction before the API reports success.

```mermaid
flowchart TD
    Tools["Swagger UI, curl and API tests"] --> API["FastAPI /v1 routes"]
    Browser["Web app from Phase 8"] --> Proxy["Dev proxy or same-origin production proxy"]
    Proxy --> API
    API --> Access["Validate input and resolve bearer identity"]
    Access --> Admin["HR administration"]
    Access --> Commands["Submit, edit, approve, reject or cancel"]
    Access --> Queries["Scoped lists, details and balances"]
    Commands --> Tx["Check rules inside one write transaction"]
    Tx --> DAL["SQLAlchemy repositories and pooled Psycopg connections"]
    Admin --> DAL
    Queries --> DAL
    Seed["Seed and token CLI"] --> DAL
    DAL --> DB[("PostgreSQL 17")]
    Migrator["Alembic migration role"] --> DB
```

| Layer | Choice | Responsibility |
|---|---|---|
| Environment | Antigravity IDE, Git, uv; Claude Code CLI for the hackathon | Review plans and diffs, lock dependencies and capture reproducible evidence. |
| HTTP API | FastAPI, Pydantic v2, Uvicorn | Validate inputs, expose OpenAPI, map business errors to HTTP, and serialize responses. |
| Application logic | Python services and a pure calendar function | Enforce reporting relationships, date rules, visibility, workflow transitions and annual balances. |
| Persistence | PostgreSQL 17, SQLAlchemy 2.x, Psycopg 3 and Alembic | Use row locks for decisions, a partial GiST exclusion constraint for active intervals, and versioned schema changes. |
| Backend verification | pytest, FastAPI TestClient, HTTPX, independent database connections | Test the public API and final database state, including concurrency. |
| Web UI, from Phase 8 | React, TypeScript, Vite, browser fetch | Display server data and errors. Proxy /v1 to FastAPI in development. Keep the bearer token in memory for the demo. |
| Deployment | Linux, systemd/Uvicorn, persistent PostgreSQL or a managed PostgreSQL instance, and an HTTPS reverse proxy | Run migrations once per release. From Phase 10, serve the web build at / and forward API paths unchanged. |

**Integrations to finish before UI development.** Verify the bearer identity lookup against active stored employees, API reads and writes against the real database, the calendar against HR-configured holidays, the migration/seed/token CLI against the same database, and real HTTP calls against the running service. The brief specifies no external HR system, email service, SSO provider or LLM dependency. Antigravity and Claude Code are development tools. A panel member should be able to run the backend with fictional data and no AI credentials.

### Repository structure

Keep the existing backend layout at the repository root. Create the frontend directory in Phase 8.

| Path | Phase | Contents |
|---|---:|---|
| `AGENTS.md`, `CLAUDE.md`, `README.md` | 1 | Shared project rules, short Claude Code pointer to those rules, and clean-checkout commands. |
| `pyproject.toml`, `uv.lock`, `.env.example` | 1 | Locked Python dependencies and demo URL settings for the application, migrations and tests, plus `APP_TIMEZONE`. |
| `app/main.py`, `app/schemas.py`, `app/errors.py` | 1 onward | FastAPI app factory, request/response types and error mapping. |
| `compose.yaml`, `db/bootstrap/010_roles.sql`, `db/grants.sql` | 2 | PostgreSQL development/test instances, role bootstrap and runtime grants. |
| `app/db/session.py`, `app/db/models.py`, `app/admin.py` | 2 | Engine and sessions, typed ORM mappings, demo seed and token administration. |
| `alembic.ini`, `migrations/env.py`, `migrations/versions/` | 2 onward | Environment-driven migration connection, ORM metadata and reviewed revision history. |
| `app/repositories/{employees,requests,balances}.py` | 2 onward | Session-bound queries for identity, lookup, locking, debits and filtered reads. |
| `app/auth.py`, `app/routes/` | 3 onward | Authentication and endpoints for employees, leave types, holidays, leave requests and balances. |
| `app/calendar_rules.py`, `app/leave_service.py` | 4–5 | Chargeable dates, submission, edits, decisions and cancellation. |
| `tests/` | 1–7 | Unit tests, API tests, database integration tests, and reproducible concurrency fixtures. |
| `docs/openapi.json`, `docs/backend-acceptance.md`, `docs/design.md`, `docs/claude-code.md` | 6–7 | UI contract, actual acceptance evidence and hackathon handoff. |
| `frontend/src/api/`, `frontend/src/features/`, `frontend/src/components/` | 8–9 | HTTP client and types, employee/manager/HR screens, reusable form and table controls. |
| `frontend/e2e/`, `deploy/` | 7–10 | Browser acceptance tests in Phase 10; API service configuration in Phase 7 and same-origin routing in Phase 10. |

### Backend API contract

All business endpoints use the `/v1` prefix. Select one response shape per endpoint in Phase 6 and export the real OpenAPI schema.

| Resource | Routes to implement | Business boundary |
|---|---|---|
| Current actor | `GET /v1/me` | Resolve the opaque token to an active employee ID and role. The later UI uses this small addition for role-aware navigation. |
| Employees | Collection GET/POST; item GET/PATCH/DELETE at `/v1/employees` | HR manages the directory. DELETE deactivates while preserving history. Scope reads to the caller. |
| Leave policies | Collection GET/POST and item GET/PATCH/DELETE for `/v1/leave-types`; list/add/update/remove configured holidays at `/v1/holidays` | HR controls yearly allowances and holidays. Retire a leave type for new submissions. |
| Requests | `GET/POST /v1/leave-requests` and `GET/PATCH/DELETE /v1/leave-requests/{id}` | Owners submit and edit eligible pending requests. DELETE invokes the same guarded cancellation as the explicit cancel action. |
| Decisions | `POST /v1/leave-requests/{id}/approve`, `/reject`, `/cancel` | A current direct manager approves/rejects; an owner cancels before the start date. All terminal states are final. |
| Balances | `GET /v1/employees/{id}/balances?year=2027` | Return yearly allowance and remaining days per leave type within the caller's scope. |
| Operational endpoints | `/health/live`, `/health/ready`, `/docs`, `/openapi.json` | Process health, database/schema readiness, interactive API documentation and machine-readable contract. |

Use 201 for creation, 200 for reads/explicit decisions and 204 for successful deletion or deactivation. Use 401 for missing/invalid identity, 403 for forbidden actions, 404 for absent or hidden reads, 409 for state/overlap/balance conflicts and 422 for invalid input. A timed-out database lock can return retryable 503. Keep a stable error code such as `OVERLAPPING_LEAVE` or `INSUFFICIENT_BALANCE` alongside a human-readable message.

## PostgreSQL implementation reference

Use this section while implementing Phases 2–7. The examples assume PostgreSQL **17** in local development and CI, SQLAlchemy **2.x** using its synchronous API, Psycopg **3**, and Alembic. Keep the same PostgreSQL major version in staging and deployment. The database design assumes a new LeaveFlow installation. If the repository already contains data that must survive, inventory it first and plan a one-time import and reconciliation before switching connections.

### 1. Start PostgreSQL for development and tests

Run the API on the Ubuntu host and PostgreSQL in Docker Compose. Give tests their own database server, credentials configuration and port. The following Compose example uses the same *fictional local credentials* on two isolated instances for convenience. The test instance stores data in memory for the life of its container. Keep the development database on a named volume.

**Create `compose.yaml`.**

```yaml
x-pg: &pg
  image: postgres:17
  environment: &pg-env
    POSTGRES_USER: lf_owner
    POSTGRES_PASSWORD: ${PG_OWNER_PASSWORD:?set PG_OWNER_PASSWORD}
    LEAVEFLOW_APP_PASSWORD: ${PG_APP_PASSWORD:?set PG_APP_PASSWORD}
    POSTGRES_DB: leaveflow_dev
  healthcheck:
    test: ["CMD-SHELL", "pg_isready -U $$POSTGRES_USER -d $$POSTGRES_DB"]
    interval: 3s
    timeout: 3s
    retries: 20

services:
  db:
    <<: *pg
    ports: ["127.0.0.1:55432:5432"]
    volumes:
      - leaveflow_pg:/var/lib/postgresql/data
      - ./db/bootstrap:/docker-entrypoint-initdb.d:ro
  db-test:
    <<: *pg
    profiles: ["test"]
    environment:
      <<: *pg-env
      POSTGRES_DB: leaveflow_test
    ports: ["127.0.0.1:55433:5432"]
    tmpfs: [/var/lib/postgresql/data]
    volumes:
      - ./db/bootstrap:/docker-entrypoint-initdb.d:ro

volumes:
  leaveflow_pg:
```

**Create `db/bootstrap/010_roles.sql`.** The official image runs this script during first initialization of each local instance. The image's bootstrap owner is privileged. The API logs in as a separate application role. In hosted environments a database administrator provisions the equivalent roles and extension permissions.

```sql
\getenv api_password LEAVEFLOW_APP_PASSWORD
CREATE ROLE lf_api LOGIN PASSWORD :'api_password';
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO lf_api;
GRANT CONNECT ON DATABASE :"DBNAME" TO lf_api;
```

**Create `.env.example`** with these disposable sample values. Copy it to a gitignored `.env`. The four URLs distinguish development/test and application/migration access. Keep passwords URL-encoded if they contain URI-reserved characters. Replace demo values when deploying. A containerized API on the Compose network uses `db:5432`; the host-based API uses the published loopback port.

```dotenv
PG_OWNER_PASSWORD=demo_owner_only
PG_APP_PASSWORD=demo_api_only
DATABASE_URL=postgresql+psycopg://lf_api:demo_api_only@127.0.0.1:55432/leaveflow_dev
MIGRATION_DATABASE_URL=postgresql+psycopg://lf_owner:demo_owner_only@127.0.0.1:55432/leaveflow_dev
TEST_DATABASE_URL=postgresql+psycopg://lf_api:demo_api_only@127.0.0.1:55433/leaveflow_test
TEST_MIGRATION_DATABASE_URL=postgresql+psycopg://lf_owner:demo_owner_only@127.0.0.1:55433/leaveflow_test
APP_TIMEZONE=Asia/Kolkata
```

**From the repository root**, use these commands after the Phase 1 project files exist. Copy the example only when setting up a new checkout. The explicit environment export makes the settings available to both Alembic and the application.

```bash
test -f .env || cp .env.example .env
set -a
. ./.env
set +a
docker compose --profile test up -d --wait db db-test
docker compose exec -T db psql -U lf_owner -d leaveflow_dev -c 'SELECT current_database(), version()'
```

After migrations and grants, verify an actual application-role connection from the host. A successful container health check alone only establishes that PostgreSQL is accepting connections.

```bash
uv run python - <<'PYTHON'
import os
from sqlalchemy import create_engine, text

with create_engine(os.environ["DATABASE_URL"]).connect() as conn:
    row = conn.execute(text("SELECT current_database(), current_user")).one()
    assert tuple(row) == ("leaveflow_dev", "lf_api")
    print("Connected to the development database as the application role.")
PYTHON
```

### 2. Define the schema and relationships

Use `BIGINT GENERATED BY DEFAULT AS IDENTITY` for surrogate IDs, `DATE` for full days, `TIMESTAMPTZ` for event times, and `INTEGER` for allowances and charges. Use text columns with named CHECK constraints for roles and request states. Required columns are NOT NULL; the allowed nullable columns below are intentional. Start generated employee/type IDs at 1000 if you reserve low IDs for demo fixtures.

```mermaid
erDiagram
    EMPLOYEES o|--o{ EMPLOYEES : manages
    EMPLOYEES ||--o{ API_TOKENS : authenticates
    EMPLOYEES ||--o{ LEAVE_REQUESTS : requests
    EMPLOYEES o|--o{ LEAVE_REQUESTS : decides
    LEAVE_TYPES ||--o{ LEAVE_REQUESTS : classifies
    LEAVE_REQUESTS ||--o{ REQUEST_WORKDAYS : snapshots
    EMPLOYEES ||--o{ BALANCES : owns
    LEAVE_TYPES ||--o{ BALANCES : allocates
```

Holidays are a calendar input selected by date. The service materializes eligible dates in `request_workdays` so a later calendar change does not rewrite an earlier approval. Each valid submitted request has at least one workday; the service enforces that when writing the snapshot.

| Table | Key columns and relationships | Integrity rule |
|---|---|---|
| `employees` | `id` PK, `name`, `email`, `role`, `manager_id` nullable FK → employees.id, `active` | Unique normalized email; role in employee, manager, hr; prevent self-management. Validate the manager's active role and reporting cycles in HR administration. |
| `api_tokens` | `token_hash BYTEA` PK, `employee_id` FK → employees.id, `created_at` | Store the digest of a high-entropy opaque token. Revocation deletes the token row. |
| `leave_types` | `id` PK, unique `code`, `name`, `yearly_allowance`, `active` | Allowance ≥ 0. Retire obsolete types to preserve historical references. |
| `holidays` | `day DATE` PK, `label` | One entry per organization holiday. A weekend holiday removes no extra weekday. |
| `leave_requests` | `id` PK, `employee_id` FK, `leave_type_id` FK, `start_date`, `end_date`, optional `reason`, `status`, `created_at`, nullable `acted_by` FK → employees.id and `acted_at` | End ≥ start. Default PENDING. Require actor/time on terminal rows and null actor/time on pending rows. Active dates may not overlap for the same employee. |
| `request_workdays` | PK `(request_id, work_date)`; request_id FK → leave_requests.id | One chargeable day per request/date. Use dates to group charges by calendar year. |
| `balances` | PK `(employee_id, leave_type_id, year)`; both IDs are FKs; `allowance`, `remaining` | `CHECK (allowance >= 0 AND remaining BETWEEN 0 AND allowance)`. Initialize from the current leave-type allowance with `ON CONFLICT DO NOTHING`. Existing annual allowances retain their values. |

Index `employees(manager_id)`, `api_tokens(employee_id)`, and `leave_requests(employee_id, created_at DESC, id DESC)`. Add `(created_at DESC, id DESC)` for the HR-wide list. The primary key on balances serves employee/type/year lookups. Verify plans with representative data before adding more indexes.

### 3. Version the schema with Alembic

1. From Phase 1 add `sqlalchemy>=2,<3`, `psycopg[binary]>=3,<4` and `alembic` to the locked environment. Run `uv run alembic init migrations` only to initialize a new migration directory.
2. In `migrations/env.py`, import model metadata, open a connection from `MIGRATION_DATABASE_URL`, and pass it to `context.configure(connection=connection, target_metadata=Base.metadata)`. Read the URL directly from the environment. Put only non-secret defaults in `alembic.ini`.
3. Commit revision `0001_core` for tables, keys, checks and indexes. Commit `0002_active_overlap` for the extension and exclusion constraint below. Review generated revisions by hand. Explicitly define the exclusion constraint because autogeneration can omit it. Existing deployments must resolve any active overlaps before installing this constraint.
4. Apply both revisions to development and test databases. Run the following `psql` grants file as the owner after migration. Extend grants for new objects in future releases. Use `SELECT version_num FROM alembic_version` along with a database probe in readiness; liveness stays independent of PostgreSQL.
5. Validate a blank upgrade, a repeated `upgrade head`, and an upgrade from the previous revision with fixture data. Rehearse downgrade/upgrade on a disposable test database. Drop the named exclusion constraint in the downgrade for `0002`; leave extension ownership and removal to the environment administrator.

For a new schema, create each empty revision using `uv run alembic revision --rev-id 0001_core -m "core tables"` and then `uv run alembic revision --rev-id 0002_active_overlap -m "active leave overlap"`. Implement and review both upgrade/downgrade functions before applying. The second revision must reference `0001_core` as its parent.

**Core SQL for revision `0002_active_overlap`** (execute each statement with `op.execute`).

```sql
CREATE EXTENSION IF NOT EXISTS btree_gist;

ALTER TABLE leave_requests
ADD CONSTRAINT ex_leave_requests_active_dates
EXCLUDE USING gist (
    employee_id WITH =,
    daterange(start_date, end_date, '[]') WITH &&
)
WHERE (status IN ('PENDING', 'APPROVED'));
```

The inclusive range catches shared start/end dates. Omitting leave type from the key makes the constraint apply across all types. A rejected or cancelled request releases its dates. Map only SQLSTATE `23P01` with constraint name `ex_leave_requests_active_dates` to `409 OVERLAPPING_LEAVE` after transaction rollback. A friendly pre-check can improve messages, but the constraint also handles concurrent inserts and edits.

**Create `db/grants.sql`** and apply it in each database. This example gives the application DML on its business tables and read access to migration state. A production release uses its migration identity for DDL; the API process receives only the runtime URL.

```sql
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
    employees, api_tokens, leave_types, holidays,
    leave_requests, request_workdays, balances TO lf_api;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO lf_api;
GRANT SELECT ON TABLE alembic_version TO lf_api;
```

```bash
uv run alembic upgrade head
docker compose exec -T db psql -v ON_ERROR_STOP=1 -U lf_owner -d leaveflow_dev < db/grants.sql
MIGRATION_DATABASE_URL="$TEST_MIGRATION_DATABASE_URL" uv run alembic upgrade head
docker compose exec -T db-test psql -v ON_ERROR_STOP=1 -U lf_owner -d leaveflow_test < db/grants.sql
uv run alembic current
```

### 4. Implement the data access layer

Use synchronous FastAPI route functions and SQLAlchemy 2.x sessions. Build one pooled engine per application process and dispose of it at shutdown. Inject a fresh session for each request or CLI operation. Configure pool size and overflow to fit the server's connection budget across all workers. A small demo can start at five pooled connections plus five overflow connections per process. In production, use the provider's private endpoint and verified TLS connection settings.

```python
import os
from collections.abc import Iterator
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

engine = create_engine(
    os.environ["DATABASE_URL"],
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=5,
    pool_timeout=10,
    isolation_level="READ COMMITTED",
)
SessionFactory = sessionmaker(engine, expire_on_commit=False)

def get_session() -> Iterator[Session]:
    with SessionFactory() as session:
        yield session
```

| Component | Responsibilities |
|---|---|
| API route | Parse input and the bearer credential. Pass them and the session to the service. Return typed responses and map known domain errors. |
| Application service | Own one `with session.begin():` per command. Perform the first database lookup, including authentication, inside this boundary so SQLAlchemy's automatic transaction start does not conflict with an explicit begin. Build success responses only after the context commits. |
| Data access functions | Accept the existing session and bind query parameters. Implement actor lookup, request locking, snapshot writes, guarded annual debits and paginated scoped reads. Flush as needed; the service owns commit/rollback. Group functions by domain, without a generic CRUD base class. |
| Test fixtures | Inject a session factory pointing at `TEST_DATABASE_URL`. Use committed fixtures and separate real connections for HTTP races. Run test setup/cleanup with the test owner on the isolated database. Verify its identity before any cleanup. |

**Example repository calls.** Use the mapped class names from `app/db/models.py`. The debit returns the new balance, including a successful zero; `None` means the update matched no row. The service handles that case and raises an error that rolls back its transaction.

```python
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from app.db.models import Balance, LeaveRequest

def get_for_decision(session: Session, request_id: int) -> LeaveRequest | None:
    query = (
        select(LeaveRequest)
        .where(LeaveRequest.id == request_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return session.scalar(query)

def try_debit(session: Session, employee_id: int, type_id: int,
              year: int, days: int) -> int | None:
    if days <= 0:
        raise ValueError("A leave debit requires a positive number of days")
    statement = (
        update(Balance)
        .where(Balance.employee_id == employee_id,
               Balance.leave_type_id == type_id,
               Balance.year == year,
               Balance.remaining >= days)
        .values(remaining=Balance.remaining - days)
        .returning(Balance.remaining)
    )
    return session.execute(statement).scalar_one_or_none()
```

**Approval transaction at READ COMMITTED**

1. Authenticate the actor. Fetch the request by ID with `SELECT ... FOR UPDATE` (SQLAlchemy `.with_for_update()`). Lock by ID and inspect the returned state after any wait. Re-read and verify current authority inside this transaction. To order a concurrent manager reassignment/deactivation against a decision, take shared locks on the actor and employee rows in ascending ID order and check the locked values. Avoid reusing a stale ORM object after waiting; use fresh projections or `populate_existing=True`.
2. Require PENDING and the current direct manager for approval/rejection. Cancellation requires the owner and a local date before the start. Enforce the same guard for DELETE. Serialize edits and all decisions on the same request row.
3. For approval, group saved work dates by year. Process annual buckets in ascending key order. For each, issue the conditional update below and require one returned row. This covers different requests competing for the same balance. On shortage raise a domain error; this rolls back earlier years as well.
4. Within the same transaction update the request status, actor and decision time, guarded by `status = 'PENDING'`. Commit once. After a duplicate approval waits for the row lock, the second operation sees a terminal state and returns 409. A deadlock or transient lock timeout has a different cause from insufficient balance; roll back the whole operation. Retry a confirmed deadlock (40P01) from the start with a fresh transaction and a small bounded retry count, then re-evaluate conflicts against committed data. Return 503 on exhausted transient retries. Keep external side effects outside the retried transaction.

```sql
UPDATE balances
SET remaining = remaining - :days
WHERE employee_id = :employee_id
  AND leave_type_id = :leave_type_id
  AND year = :year
  AND remaining >= :days
RETURNING remaining;
```

The `:name` placeholders above are for SQLAlchemy `text()`. Submission and edits check each year's available balance without reserving days. Only the approval transaction charges the stored workday snapshot. Keep ownership and state server-controlled. The database exclusion constraint provides the final check on overlapping active requests even when two submissions pass validation at the same time.

### 5. Back up and rehearse a restore

For local rehearsal, use the PostgreSQL tools packaged with the server image. Run this against a fictional development dataset. Choose a new restore database name each time. Keep dumps out of Git. In deployment, use the provider's backup policy or the matching PostgreSQL client utilities, provision roles separately, and test the restored schema, grants, row counts and the known approved balance.

```bash
mkdir -p backups
docker compose exec -T db pg_dump -U lf_owner -d leaveflow_dev -Fc > backups/leaveflow-demo.dump
docker compose exec -T db createdb -U lf_owner leaveflow_restore_check
docker compose exec -T db pg_restore --exit-on-error -U lf_owner -d leaveflow_restore_check < backups/leaveflow-demo.dump
docker compose exec -T db psql -U lf_owner -d leaveflow_restore_check -c 'SELECT version_num FROM alembic_version'
```


## Phases and Antigravity prompts

Use the Phase 1 prompt first. Use each later numbered prompt only after explicit approval of its predecessor. Each is written for the project folder containing this playbook. The workspace rule supplies the reporting and testing instructions that apply to every phase.

### Phase 1 • Create a runnable backend skeleton

**Depends on** an empty or existing LeaveFlow checkout. **Deliverable** is a runnable service with a locked Python environment.

1. Inspect the checkout. Pin Python 3.12. Use uv to lock FastAPI, Pydantic, Uvicorn, SQLAlchemy 2.x, Psycopg 3, Alembic, pytest and HTTPX. Document Docker Compose as the local PostgreSQL prerequisite.
2. Create the app entry point, liveness route, test fixture, sample environment and README commands. Add project rules and a short Claude Code instruction file.
3. Run the health test and open Swagger. Check the diff for existing files that must be preserved.

**Antigravity prompt**

```text
Read docs/LeaveFlow-Antigravity-Playbook.md and inspect the repository. Implement Phase 1 only. Establish the locked Python 3.12/FastAPI environment, app entry point, GET /health/live, a real smoke test, the four PostgreSQL URL settings in .env.example, and README startup instructions. Lock SQLAlchemy 2.x, Psycopg 3 and Alembic. Include how to check Docker Compose availability. Keep liveness independent of database readiness. Preserve any existing working files. Add a concise CLAUDE.md pointing to the shared project rules. Run the test and show how to start the API and open /docs. Keep the repository backend-only.

Verify all deliverables, show the review checklist and actual test results, and stop for Harsha’s explicit Phase 1 approval. Wait for that approval before starting Phase 2.
```

### Phase 2 • Provision PostgreSQL and implement persistence

**Depends on** Phase 1. **Deliverable** is a repeatable PostgreSQL environment, a migrated schema, session-based data access and a usable fictional dataset.

1. Follow the PostgreSQL implementation reference above. Start development and isolated test servers, validate the four role-specific URLs, and create declarative mappings for the seven related tables.
2. Implement the two Alembic revisions, foreign keys, named checks, indexes and active-overlap constraint. Apply and verify grants as the owner; confirm the API role can read/write business data and cannot create application tables. Wire the session factory, repositories and database/schema readiness.
3. Seed employee Mira (11), her manager Sam (10), unrelated manager Lee (20), his employee Dev (21), and HR Kim (30). Seed annual/sick/casual, the fictional holiday, and Mira's five annual days. Verify repeat migration and seeding preserve existing balances and decisions.

**Antigravity prompt**

```text
Confirm Harsha explicitly approved Phase 1 before starting this phase. Implement Phase 2 using the PostgreSQL reference in this file. Deliver compose.yaml, role bootstrap, .env.example, typed SQLAlchemy models, engine/session factory, session-based repositories, Alembic revisions 0001_core and 0002_active_overlap, runtime grants, readiness, and seed-demo. Use a separate PostgreSQL test database. Apply migrations as owner and run the API as lf_api. Include btree_gist and the partial exclusion constraint with inclusive dates, roles, status, balance and referential constraints. Run migration, re-migration, seed, re-seed, constraint and permission tests. Show the commands and actual results without connection secrets.

Verify all deliverables, show the review checklist and actual test results, and stop for Harsha’s explicit Phase 2 approval. Wait for that approval before starting Phase 3.
```

### Phase 3 • Authenticate users and expose HR administration

**Depends on** Phase 2. **Deliverable** is authenticated access and working HR CRUD.

1. Issue a random per-employee bearer token from an operator command. Store its digest, resolve active employees on every request, and return the caller's identity through `GET /v1/me`.
2. Implement HR management for employees, leave types and holidays. Validate manager assignments; keep references intact when an employee is deactivated or a leave type is retired.
3. Exercise employee, direct manager, unrelated manager and HR identities with different tokens. Test scoped reads and unauthorized mutations using the public API.

**Antigravity prompt**

```text
Confirm Harsha explicitly approved Phase 2 before starting this phase. Implement Phase 3. Add issue-token --employee-id, bearer authentication, GET /v1/me, and the employee, leave-type and holiday endpoints from the contract. Use the PostgreSQL employee/token repositories under the configured application role. Store only the digest of a randomly generated token. Derive roles and reporting lines from the database. HR owns administrative writes; ordinary staff read within their scope. Preserve history on retirement/deactivation and reject invalid reporting relationships. Test missing, invalid and inactive identities, a forbidden HR write, and an authorized HR calendar update. Show a sanitized Swagger or curl example.

Verify all deliverables, show the review checklist and actual test results, and stop for Harsha’s explicit Phase 3 approval. Wait for that approval before starting Phase 4.
```

### Phase 4 • Submit and edit leave

**Depends on** Phases 2 and 3. **Deliverable** is a real, validated pending request and its chargeable dates.

1. Count inclusive working dates, excluding Saturdays, Sundays and configured holidays. Reject reversed dates and zero chargeable days. Save the dates on submission; refresh them when a permitted edit changes the dates.
2. In one transaction, refuse any calendar overlap with the same employee's pending/approved leave across all types. Check each relevant year's available balance. Creating a pending request makes no deduction.
3. Permit owner edits only while pending and before the original start date. Exclude the request itself from overlap checks, revalidate changes, and preserve the original row and working dates when validation fails.

**Antigravity prompt**

```text
Confirm Harsha explicitly approved Phase 3 before starting this phase. Implement Phase 4. Write a pure working-date calculator and the submit and edit endpoints. Use inclusive dates, configurable holidays, the organization's timezone for edit cutoffs, and separate balance buckets per calendar year. Use one service transaction and the named PostgreSQL exclusion constraint for race-safe inserts and edits. Retry a rolled-back deadlock from the beginning so concurrent conflicts resolve against the committed winner. Translate its 23P01 violation into 409 only after rollback. Refuse insufficient funds on submission; deduct nothing. Save chargeable dates and preserve them on a reason-only edit. Test Mira's 15–19 January 2027 example, reversed dates, a zero-day interval, an endpoint-touching overlap across leave types, an excessive request, an invalid edit and two concurrent overlapping inserts through separate PostgreSQL connections. Assert the persisted status and balance.

Verify all deliverables, show the review checklist and actual test results, and stop for Harsha’s explicit Phase 4 approval. Wait for that approval before starting Phase 5.
```

### Phase 5 • Complete workflow decisions and atomic balance updates

**Depends on** Phase 4. **Deliverable** is the complete state machine, including concurrency behavior.

1. Implement the three transitions from PENDING. Validate the current direct manager for approval/rejection. For cancellation require ownership and `today < start_date` using the configured timezone. Route DELETE through cancellation.
2. Use a short PostgreSQL transaction at READ COMMITTED. Select the request by ID with FOR UPDATE, then check current actor, current manager/owner and state as described in the data access section. On approval recheck funds and update each balance with `remaining >= charge`. Record the actor and change the pending status within the same commit. Roll back the entire operation on failure.
3. Run races on separate PostgreSQL connections to the same isolated test database. Verify the second decision sees the committed state. Also test distinct requests competing for funds and a cross-year rollback.

**Antigravity prompt**

```text
Confirm Harsha explicitly approved Phase 4 before starting this phase. Implement Phase 5 using one decision service for approve, reject and cancel. Select the request FOR UPDATE and check the active actor, current direct manager or owner, and PENDING inside a single SQLAlchemy transaction. Debit annual rows in deterministic order with UPDATE ... WHERE remaining >= charge RETURNING; commit the status update and all debits together. Reject and cancel without a debit. Refuse owner cancellation on or after the local start date and every transition out of a terminal state. Make DELETE reuse the cancellation logic. Test unauthorized managers, HR, all terminal states and two independent HTTP clients approving the same two-day request. Require statuses [200, 409], one approved record and three remaining days. Test different requests competing for funds and cross-year rollback.

Verify all deliverables, show the review checklist and actual test results, and stop for Harsha’s explicit Phase 5 approval. Wait for that approval before starting Phase 6.
```

### Phase 6 • Finish list queries, real integrations and the UI contract

**Depends on** Phases 3–5. **Deliverable** is the complete public API and a versioned contract a frontend developer can consume.

1. Implement filtered request lists, request detail and yearly balances. Scope employees to self, managers to self and direct reports, and HR to the organization. Apply identical scope to totals.
2. Support status, employee, either/both date bounds, page and page size. Match intersecting date ranges, validate the bounds, and use stable ordering with an ID tie-breaker.
3. Start a real API process against a temporary migrated database. Use actual bearer tokens and HTTP to exercise HR calendar configuration, submission, manager decision, filtered list and balance. Export OpenAPI, document errors and give sample request/response pairs. Keep UI concerns in the later phases.

**Antigravity prompt**

```text
Confirm Harsha explicitly approved Phase 5 before starting this phase. Complete Phase 6. Implement the scoped list, detail and yearly balance APIs. Support status, employee_id, date_from, date_to, page and page_size. Match intersecting dates, accept either date bound, and protect both items and totals with the same scope. Document the success and error responses, including pagination and per-role visibility. Export docs/openapi.json from the running implementation. Run a localhost HTTP smoke test using real migrations, an isolated PostgreSQL database and issued demo tokens, from HR holiday setup to submission, approval, filtered list and balance. Report the evidence with tokens redacted. Keep the change backend-only.

Verify all deliverables, show the review checklist and actual test results, and stop for Harsha’s explicit Phase 6 approval. Wait for that approval before starting Phase 7.
```

### Phase 7 • Prove the backend can ship independently

**Depends on** all backend features. **Deliverable** is the tested backend revision, its contract and a recorded backend acceptance result. A clean local or staging instance suffices; an external hosting account is optional.

1. Run from a clean checkout with locked dependencies. Start a fresh PostgreSQL test service, apply real Alembic migrations and grants, and use independent sessions/connections. Make the test configuration select the test application URL explicitly. For CI, use a PostgreSQL 17 service with the same extension and role setup. Run the whole suite, including all six panel checks listed below.
2. Start the API on its own, run an authenticated smoke test, restart it, and fetch the approved request and balance again. Prepare a one-host service/backup runbook. Exercise backup and restore on a disposable database and check the restored records. Capture the actual tested revision or tree alongside the evidence.
3. Compare the exported contract with the current routes. Write `docs/backend-acceptance.md`, the one-page design note, and the actual Claude Code usage note. Move to Phase 8 only after the backend acceptance conditions pass and Harsha explicitly approves Phase 7. A failing test belongs in this phase and gets fixed and rerun.

**Antigravity prompt**

```text
Confirm Harsha explicitly approved Phase 6 before starting this phase. Perform the Phase 7 backend release check. Work from a clean checkout of the revision under test and a fresh PostgreSQL 17 test instance. Apply Alembic migrations and runtime grants; run API tests with the application role. Test simultaneous overlapping inserts, competing balance debits, and terminal decisions on separate connections. Use the backend acceptance table in this playbook as the checklist. Run all tests, start the API, verify /docs and /openapi.json, run the real two-user HTTP flow, restart the process and verify persistence. Exercise pg_dump and pg_restore on a separately named disposable database and confirm the expected balance and migration version. Confirm the exported contract matches the running app. Fix backend defects and rerun affected and full checks. Record exact commands, actual pass counts, revision and any unverified items in docs/backend-acceptance.md. Mark the backend ready only when every required check passes. End this phase before creating frontend files.

Verify all deliverables, show the review checklist and actual test results, and stop for Harsha’s explicit Phase 7 approval. Wait for that approval before starting Phase 8.
```

#### Backend acceptance record required before Phase 8

| Check | Evidence to record |
|---|---|
| Panel 1 • Overlap | A conflicting pending or approved interval returns 409 with a clear body. Two concurrent overlapping submissions yield one 201 and one 409. Rejected/cancelled intervals release the dates. |
| Panel 2 • Insufficient balance | Six working days requested against five fails at submission. No pending record or debit. |
| Panel 3 • Wrong approver | Employee, unrelated manager and HR receive 403. Request remains pending. |
| Panel 4 • Simultaneous approval | Two clients, two connections, one pending two-day request. One 200, one 409, exactly one debit. |
| Panel 5 • Calendar | 15–19 January 2027 with the 18th configured as a holiday yields Friday and Tuesday only. |
| Panel 6 • Clean start | At least 15 meaningful pytest tests pass from a clean checkout; Swagger and the OpenAPI schema load. |
| Remaining core | Employee/type/request CRUD, exact terminal states, cancellation cutoff, pagination and scoped counts, cross-year rollback and no negative balance all have passing checks. |
| PostgreSQL readiness | Fresh and incremental upgrades succeed, the API role has runtime access, the test database is isolated, and restore into a separate database reproduces the schema and expected balances. |
| Client handoff | Actual HTTP flow works against the migrated database. Approved record and balance survive restart. The exported contract and error examples match the service. |
| Reproducibility | README, configuration example, migration/seed/token commands, design note, real Claude Code usage note, and a verified backup/restore procedure are present. |

**Useful backend commands after their implementing phases**

```bash
uv sync --locked
# After exporting .env and applying the migrations and grants in the PostgreSQL reference
uv run alembic current
uv run python -m app.admin seed-demo
uv run python -m app.admin issue-token --employee-id 11
uv run python -m app.admin issue-token --employee-id 10
DATABASE_URL="$TEST_DATABASE_URL" MIGRATION_DATABASE_URL="$TEST_MIGRATION_DATABASE_URL" uv run pytest -q
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Use a disposable demo database for seeded workflows, issue tokens in a private terminal, and omit credentials from transcripts. The final command runs the API in the foreground. From another terminal, try `curl -fsS http://127.0.0.1:8000/health/ready`. The running service also exposes `/docs` and `/openapi.json`.

### Phase 8 • Start the UI and connect the first screen

**Depends on** the recorded passing Phase 7 backend revision and Harsha’s explicit Phase 7 approval. **Deliverable** is a browser that can identify a real user and display their real balance.

1. Scaffold `frontend/` with React, TypeScript and Vite. Pin a Node release supported by the chosen Vite version and commit the frontend lockfile. Keep backend setup and tests independent of Node.
2. Implement one API client targeting relative `/v1` URLs. During local development, have Vite proxy those calls to `http://127.0.0.1:8000`. Type the client from the accepted OpenAPI contract.
3. For the demo, accept an operator-issued token, keep it in memory and call `/v1/me`. Use the returned employee ID to retrieve and render balances. Handle loading, empty data, expired/revoked identity and service failures.

**Antigravity prompt**

```text
Confirm Harsha explicitly approved Phase 7 before starting this phase. Begin Phase 8 after checking docs/backend-acceptance.md for the passing backend revision. Read docs/openapi.json. Create the React, TypeScript and Vite app under frontend/. Build one typed HTTP client with a /v1 development proxy to localhost:8000 and support JSON, empty 204 responses and structured API errors. Implement the demo token entry and sign-out flow with the token in memory. Fetch GET /v1/me and the signed-in employee's real yearly balances. Cover loading, empty and 401 states. Verify in a browser against the running accepted API, run the frontend build and record the observed result.

Verify all deliverables, show the review checklist and actual test results, and stop for Harsha’s explicit Phase 8 approval. Wait for that approval before starting Phase 9.
```

### Phase 9 • Complete employee, manager and HR workflows in the UI

**Depends on** Phase 8. **Deliverable** is a usable web client for all three roles.

1. Build the employee request form, own request list, details, pending edit/cancel controls and balance view. Display the server's chargeable days and exact validation messages.
2. Build the manager's direct-report queue, approve/reject controls and request detail. Build HR employee, leave-type and holiday maintenance plus organization-wide filters. Use paginated data and authorized role scopes.
3. After each successful mutation, refetch affected requests, filtered totals and balances. Handle stale actions and 409 conflicts by showing the server message and reloading data. Prevent repeated clicks while a request is in flight.

**Antigravity prompt**

```text
Confirm Harsha explicitly approved Phase 8 before starting this phase. Implement Phase 9 against the accepted /v1 API. Build employee submit/list/detail/edit/cancel, the direct-manager approval queue, and HR management of people, leave types and holidays. Integrate status/date/employee filters and pagination. Display server-computed days and balances, refetch after mutations, and handle forbidden actions, stale data and conflicts. Add accessible labels, keyboard-operable forms and useful loading/empty/error states. Verify the employee and manager flows with separate authenticated browser contexts and demonstrate an HR calendar change. If you discover a contract defect, add a backend regression test, fix and re-export the contract, and rerun backend acceptance before depending on the change.

Verify all deliverables, show the review checklist and actual test results, and stop for Harsha’s explicit Phase 9 approval. Wait for that approval before starting Phase 10.
```

### Phase 10 • Verify and deploy the complete application

**Depends on** Phases 7–9. **Deliverable** is a repeatable integrated release and five-minute demo.

1. Run the full backend suite and browser end-to-end tests with Playwright or the project's existing browser test runner. Exercise employee submission, manager approval, unrelated-manager denial, future cancellation, filter visibility and an HR update using isolated fictional data.
2. Build the frontend for production. Serve static files at the root and route `/v1/*`, `/docs`, `/openapi.json` and `/health/*` to FastAPI before any single-page-app fallback. Run Uvicorn under systemd with a runtime PostgreSQL URL supplied by the service environment. Deploy PostgreSQL with persistent storage or use a managed PostgreSQL 17 database that supports btree_gist.
3. Back up first, then run Alembic once with the release role against the same database used by the service and apply grants for any new objects. Verify HTTPS routing and browser flows on the configured host, then restart and verify data persistence. Keep previous assets and a compatible backend revision for rollback. Validate a backup before schema upgrades. If a host is unavailable, rehearse locally and record live deployment as pending.

**Antigravity prompt**

```text
Confirm Harsha explicitly approved Phase 9 before starting this phase. Complete Phase 10. Add and run browser end-to-end tests against the real API and a fresh demo database, using separate employee, manager and HR sessions against PostgreSQL. Run the backend suite and production frontend build. Prepare or verify same-origin static and API routing, PostgreSQL DATABASE_URL from runtime secrets, TLS for remote database connections, one-time Alembic release migrations with the migration identity, runtime grants, systemd startup, readiness checks, pg_dump/pg_restore and rollback instructions. Smoke-test the configured deployment target or a local release rehearsal; distinguish the two explicitly. Verify that an approved request and its balance survive restart. Produce the release record and a five-minute demo sequence using actual evidence and fictional data.

Verify all deliverables, show the review checklist and actual test results, and stop for Harsha’s explicit Phase 10 approval. Hand over the final release for review.
```

## How to use Claude Code within the Antigravity workflow

Use the configured hackathon CLI from the repository root. The following are sample assignments; preserve the actual prompt, changes you reviewed, any correction you made and the test outcome in `docs/claude-code.md`.

| When | Task to give the Claude Code CLI |
|---|---|
| Phase 1 planning | “Read the playbook. Map the six panel checks to tests and identify where a request could be charged twice. Show the smallest plan first.” |
| Phase 4 implementation | “Implement the pure working-date helper and its tests using the agreed example, same-day and zero-day boundaries. Run the tests and show the diff.” |
| Phase 5 tests | “Add an API-level regression test with two independent clients approving the same request. Assert both HTTP results and the committed balance.” |
| Phase 7 refactoring | “Review the decision paths for duplicated authorization or transaction handling. Refactor only if current semantics and error behavior are preserved. Run the relevant tests before and after.” |

## Sources

- [LeaveFlow hackathon brief, slides 2, 6 and 7](https://chatgpt.com/library?file_id=libfile_ab8596af2e1081919edaf9360e9f5519&account_id=personal)
- [Antigravity implementation plans](https://antigravity.google/docs/implementation-plan/) and [workspace rules](https://antigravity.google/docs/rules/)
- [Antigravity IDE review changes](https://antigravity.google/docs/ide/review-changes-editor) and [Claude Code terminal quickstart](https://code.claude.com/docs/en/quickstart)
- [PostgreSQL 17 range and exclusion constraints](https://www.postgresql.org/docs/17/rangetypes.html), [row locks](https://www.postgresql.org/docs/17/explicit-locking.html), and [transaction isolation](https://www.postgresql.org/docs/17/transaction-iso.html)
- [PostgreSQL official Docker image](https://hub.docker.com/_/postgres), [SQLAlchemy Psycopg dialect](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#module-sqlalchemy.dialects.postgresql.psycopg), and [Alembic migration generation](https://alembic.sqlalchemy.org/en/latest/autogenerate.html)
- [PostgreSQL backup formats](https://www.postgresql.org/docs/17/app-pgdump.html) and [Vite development proxy configuration](https://vite.dev/config/server-options.html#server-proxy)
