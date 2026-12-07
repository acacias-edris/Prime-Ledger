# CURRENT_TASK.md — Milestone 8 (Domestic India Edition — Production Hardening & Portfolio Cloud Launch)

**Milestone:** 8 — JWT Auth + Tenant ACLs (`F1`/`F11`), Interactive Portfolio Demo Sandbox, M7 Security Hardening, Neon PostgreSQL + RLS Cutover, Encrypted MCA Rule 3(5) Backups & Cloudflare Pages + Render Deployment

**Execution Agent:** Gemini 4 Hydrogen (Google Antigravity — New Worktree Mode)

**Target Stack:** FastAPI 0.165.0 · Pydantic v2.14+ · SQLAlchemy 2.1+ Async · Alembic 1.20.1 (`render_as_batch=True`) · `pyjwt` · `pwdlib[argon2]` · `cryptography` (Fernet) · `psycopg[binary]` (async `postgresql+psycopg://`) · Vite 6.4 · React 19.3 · Tailwind CSS v4.3.5 · TanStack Table v9

---

## 0. Scope Lock, Pre-Flight Inspection & File Manifest

### Mandatory Pre-Flight Read List (Inspect Before Editing Any File)

Read these existing repository files first so every import, model column, constraint, middleware hook, and frontend fetch wrapper aligns with the live codebase:

* `AGENTS.md`, `DESIGN_SYSTEM.md`, `TASK_STATE.md`, `UX_BACKLOG.md`
* `backend/requirements.txt`, `backend/.env.example`, `backend/pyproject.toml`
* `backend/app/core/config.py`, `backend/app/core/database.py`, `backend/app/core/tenancy.py`, `backend/app/core/money.py`, `backend/app/main.py`
* `backend/app/models/__init__.py`, `backend/app/models/company.py`, `backend/app/models/audit.py`, `backend/alembic/env.py`, and existing PostgreSQL trigger migration (`m6_audit_triggers_postgres` / latest migrations under `backend/alembic/versions/`)
* `backend/app/modules/core/` (`router.py`, `service.py`, `schemas.py`)
* `backend/app/modules/tax_india/` (`router.py`, `ytd_recon_service.py`)
* `backend/app/modules/imports/` (`parser.py`, `service.py`, `router.py`)
* `backend/app/modules/reporting/` (`excel_exporter.py`, `service.py`, `router.py`)
* `backend/app/modules/automation/` (`router.py`, `service.py`, `ocr_service.py`)
* `backend/app/modules/banking/parser.py` (`sanitize_csv_cell`)
* `backend/app/seed/dummy_company.py` and `backend/tests/conftest.py`
* `frontend/src/lib/api.ts`, `frontend/src/api/` (`bankingApi.ts`, `gstInventory.ts`, `automation.ts`, `reporting.ts`, `imports.ts`), `frontend/src/components/layout/AppShell.tsx`, `frontend/src/features/vouchers/TaxInvoicePrintView.tsx`, `frontend/src/App.tsx`



### Strict Engineering & Security Guardrails

* **Domestic India Lock:** Strictly `INR`, `INDIAN_LAKH` Indian Lakh/Crore formatting, `Apr–Mar` FY, and India GST/TDS/MCA compliance only. Zero Forex, zero US/UK tax, zero Plaid.
* **Installed Auth/Crypto/PG Stack Only:** Use `pyjwt`, `pwdlib[argon2]`, `cryptography` (Fernet), and `psycopg[binary]` (already in `backend/requirements.txt`). Do NOT install or import `passlib`, `python-jose`, Redis, or Docker.
* **Zero Floating-Point Money & Named Constraints:** Preserve `Decimal` / `MoneyNumeric18_4` across all money logic. Every `CheckConstraint`, `UniqueConstraint`, and `Index` MUST specify an explicit `name="..."`.
* **SQLite Trigger Continuity:** Do NOT alter `vouchers`, `voucher_lines`, or `audit_logs` in the new auth migration so all SQLite append-only and `version_seq` triggers remain untouched.
* **Frontend Design System Lock:** Use ONLY semantic CSS variables from `DESIGN_SYSTEM.md` (zero raw hex colors in TSX/CSS), React 19.3 (zero `forwardRef`), TanStack Table v9 (`useTable` + static `tableFeatures({...})`), and `lucide-react` icons.



### File Manifest

| Action | Path | Responsibility |
| --- | --- | --- |
| Create | `backend/app/models/auth.py` | `User` (`users`) & `CompanyMembership` (`company_memberships`) ORM models + named constraints |
| Modify | `backend/app/models/__init__.py`, `backend/alembic/env.py` | Export and register `User` & `CompanyMembership` |
| Create | `backend/alembic/versions/<rev>_m8_auth_users_and_memberships.py` | Batch-safe migration creating `users` & `company_memberships` |
| Create | `backend/alembic/versions/<rev>_m8_postgres_rls_and_indexes.py` | Dialect-guarded PostgreSQL Row-Level Security (`tenant_isolation`) + `audit_logs` privilege hardening |
| Modify | `backend/app/core/config.py`, `backend/.env.example` | Auth, Fernet, invite-gate, demo-mode, and CORS settings + production fail-fast validators |
| Create | `backend/app/core/crypto.py` | Fernet `encrypt_secret` / `decrypt_secret` utility + startup key validation |
| Create | `backend/app/core/auth.py` | Argon2id (`pwdlib`), PyJWT encode/decode, `get_current_user` & optional `require_roles` dependencies |
| Create | `backend/app/core/security.py` | PII/Financial log redaction middleware, in-memory sliding-window rate limiter, security headers middleware |
| Modify | `backend/app/core/database.py` | `psycopg` 3 async URL normalizer (`postgresql+psycopg://`), `pool_recycle=300`, SQLite WAL continuity |
| Modify | `backend/app/core/tenancy.py` | Require `get_current_user`, enforce `CompanyMembership` (`403 COMPANY_ACCESS_DENIED`), Postgres `set_config` RLS binder |
| Create | `backend/app/modules/auth/` (`__init__.py`, `schemas.py`, `service.py`, `router.py`) | `/register`, `/login`, `/demo-login`, `/me`, `/demo-reset` (trigger-safe sandbox reset) |
| Modify | `backend/app/modules/core/` (`router.py`, `service.py`, `schemas.py`) | Scope `GET /companies` & `POST /companies` to `current_user`; enforce strict raster-only SVG XSS guard on `invoice-template` |
| Modify | `backend/app/modules/tax_india/` (`router.py`, `ytd_recon_service.py`) | Scope `GET /api/v1/tax/india/ca-compliance-board` strictly to `current_user` memberships (RLS-safe on Postgres) |
| Modify | `backend/app/modules/imports/` (`parser.py`, `service.py`), `modules/automation/` (`router.py`, `service.py`), `modules/banking/router.py` | Enforce `read_only=True` + `wb.close()` + `<= 2,500` row cap, cross-tenant FK validation, Fernet encryption on integration secrets, 2 MB demo upload cap |
| Modify | `backend/app/main.py`, `backend/app/seed/dummy_company.py`, `backend/tests/conftest.py` | Mount auth router & security middleware, update `/api/v1/health`, seed `demo@ledgerprime.in` + `admin@ledgerprime.in`, auto-authenticate legacy test fixtures |
| Create | `backend/scripts/encrypted_backup.py` | MCA Rule 3(5) SQLite (`sqlite3.backup`) & PostgreSQL (`pg_dump`) gzip + Fernet backup & `--restore` CLI |
| Create | `backend/tests/test_m8_auth_security_and_hardening.py` | Full auth, ACL/IDOR, M7 hardening, backup/restore, and `@pytest.mark.postgres` Neon trigger/RLS suite |
| Create | `backend/render.yaml`, `frontend/public/_redirects`, `DEPLOYMENT.md` | Cloud (`Neon` + `Render` + `Cloudflare Pages`) & Local Offline (`systemd` + SQLite) deployment manifests |
| Create | `frontend/src/lib/auth.ts`, `frontend/src/hooks/useAuth.ts` | Token storage, auth context, `/auth/me` bootstrap, clean 401 session expiry reset |
| Modify | `frontend/src/lib/api.ts` & all `frontend/src/api/*.ts` modules | Centralize `API_BASE_URL` (`VITE_API_BASE_URL`), inject `Authorization: Bearer`, unified 401 handler |
| Create | `frontend/src/features/auth/AuthPage.tsx` | Fintech Login / Invite Sign-Up / 1-Click Demo landing screen + Render cold-start `/health` wake-up banner |
| Modify | `frontend/src/components/layout/AppShell.tsx`, `frontend/src/App.tsx`, `frontend/src/features/vouchers/TaxInvoicePrintView.tsx` | Auth gate, dismissible Interactive Demo Banner + Reset Demo CTA, Sign Out menu, `<img src={...} />` logo audit |

---

## 1. Users, Tenant Membership ACLs (`F1` + `F11`) & Alembic Migration

### 1.1 Database Models (`backend/app/models/auth.py`)

Reuse `Base` (`app.core.database`) and `_utc_now()` UTC helper. Define `CompanyRole(StrEnum)` with values `OWNER`, `ACCOUNTANT`, `DATA_ENTRY`, `AUDITOR_READONLY`.

#### `User` (`__tablename__ = "users"`)

| Column | SQLAlchemy Type | Constraints / Default | Notes |
| --- | --- | --- | --- |
| `id` | `Mapped[int]` | `primary_key=True` | Surrogate PK |
| `email` | `Mapped[str]` | `String(255)`, `nullable=False`, `unique=True`, `index=True` | Always normalized `strip().lower()` |
| `full_name` | `Mapped[str]` | `String(120)`, `nullable=False` | User display name (used as `actor_name` in `audit_logs`) |
| `hashed_password` | `Mapped[str]` | `String(255)`, `nullable=False` | Argon2id hash via `pwdlib.PasswordHash.recommended()` |
| `is_active` | `Mapped[bool]` | `Boolean`, `nullable=False`, `default=True`, `server_default="1"` | Soft account disable |
| `is_demo_user` | `Mapped[bool]` | `Boolean`, `nullable=False`, `default=False`, `server_default="0"` | Identifies public portfolio sandbox user |
| `created_at` | `Mapped[datetime]` | `DateTime(timezone=True)`, `nullable=False`, `default=_utc_now` | UTC timestamp |
| `updated_at` | `Mapped[datetime]` | `DateTime(timezone=True)`, `nullable=False`, `default=_utc_now`, `onupdate=_utc_now` | UTC timestamp |

* **Named Constraints:** `UniqueConstraint("email", name="uq_users_email")`, `CheckConstraint("length(trim(email)) >= 3", name="ck_users_email_non_empty")`.

#### `CompanyMembership` (`__tablename__ = "company_memberships"`)

| Column | SQLAlchemy Type | Constraints / Default | Notes |
| --- | --- | --- | --- |
| `id` | `Mapped[int]` | `primary_key=True` | Surrogate PK |
| `user_id` | `Mapped[int]` | `ForeignKey("users.id", ondelete="CASCADE")`, `nullable=False`, `index=True` | Member user |
| `company_id` | `Mapped[int]` | `ForeignKey("companies.id", ondelete="CASCADE")`, `nullable=False`, `index=True` | Authorized tenant company |
| `role` | `Mapped[str]` | `String(24)`, `nullable=False`, `default="OWNER"` | `'OWNER'`, `'ACCOUNTANT'`, `'DATA_ENTRY'`, `'AUDITOR_READONLY'` |
| `is_active` | `Mapped[bool]` | `Boolean`, `nullable=False`, `default=True`, `server_default="1"` | Revocable access flag |
| `created_at` | `Mapped[datetime]` | `DateTime(timezone=True)`, `nullable=False`, `default=_utc_now` | UTC timestamp |

* **Named Constraints & Indexes:**
* `UniqueConstraint("user_id", "company_id", name="uq_company_membership_user_company")`
* `CheckConstraint("role IN ('OWNER','ACCOUNTANT','DATA_ENTRY','AUDITOR_READONLY')", name="ck_company_memberships_role")`
* `Index("ix_company_memberships_user_active", "user_id", "is_active")`



#### Registration & Alembic Migration (`m8_auth_users_and_memberships`)

1. Export `User`, `CompanyMembership`, and `CompanyRole` in `backend/app/models/__init__.py`; verify `backend/alembic/env.py` imports `app.models`.
2. Generate migration via `alembic revision --autogenerate -m "m8_auth_users_and_memberships"`. Inspect the script to confirm it ONLY creates `users` and `company_memberships` with zero modifications to `vouchers`, `voucher_lines`, or `audit_logs`.

### 1.2 Settings (`backend/app/core/config.py` & `backend/.env.example`)

Extend `Settings(BaseSettings)` with:

* `secret_key: str = "dev-insecure-ledgerprime-change-me-in-production-32chars"` (env `SECRET_KEY`)
* `jwt_algorithm: str = "HS256"` (env `JWT_ALGORITHM`)
* `jwt_access_exp_minutes: int = 480` (8-hour workday session; env `JWT_ACCESS_EXP_MINUTES`)
* `field_encryption_key: str = ""` (env `LEDGERPRIME_FIELD_ENCRYPTION_KEY` — Fernet URL-safe base64 32-byte key)
* `allow_public_signup: bool = False` (env `ALLOW_PUBLIC_SIGNUP`)
* `tester_invite_code: str = ""` (env `TESTER_INVITE_CODE`)
* `demo_mode_enabled: bool = True` (env `DEMO_MODE_ENABLED`)
* `frontend_origin: str = "http://localhost:5173,[http://127.0.0.1:5173](http://127.0.0.1:5173)"` (comma-separated CORS allowlist; env `FRONTEND_ORIGIN`)
* **Production Startup Guard (invoked inside `main.py` lifespan):** When `settings.app_env.lower() == "production"`, raise `RuntimeError` immediately if `secret_key` starts with `"dev-insecure"` or `len(secret_key) < 32`, OR if `field_encryption_key` is empty/invalid for `Fernet(...)`, OR if `"*"` appears in `cors_origins`.

### 1.3 JWT Auth Core (`backend/app/core/auth.py`)

* **Password Hashing:** Instantiate `_password_hash = PasswordHash.recommended()` (Argon2id via `pwdlib[argon2]`). Precompute `_DUMMY_HASH = _password_hash.hash("ledgerprime-constant-time-dummy-2026")` once at module import so failed logins for unknown emails still execute `verify()` and prevent timing-based email enumeration.
* **JWT Helpers (PyJWT):**
* `create_access_token(*, user: User, expires_minutes: int | None = None) -> str`: Claims `sub = str(user.id)`, `email = user.email`, `is_demo = bool(user.is_demo_user)`, `iat = utc_now`, `exp = utc_now + timedelta(minutes=...)`, `jti = uuid4().hex`.
* `decode_access_token(token: str) -> dict[str, Any]`: Decodes strictly with `algorithms=[settings.jwt_algorithm]`; raises HTTP `401` (`INVALID_TOKEN` / `TOKEN_EXPIRED`) on any `jwt.InvalidTokenError`.


* **Dependencies:**
* `oauth2_bearer = HTTPBearer(auto_error=False)`
* `get_current_user(credentials, db) -> User`: Extracts Bearer token, validates JWT, fetches `User` by `int(sub)` where `is_active.is_(True)`. Missing/invalid token or inactive user returns HTTP `401 Unauthorized` (`detail={"error_code": "AUTHENTICATION_REQUIRED", "message": "..."}`) with `WWW-Authenticate: Bearer`. Attach `request.state.user_id = user.id` and `request.state.is_demo_user = user.is_demo_user` so rate-limit and upload-cap guards can read it cleanly.
* `require_company_roles(*allowed_roles: CompanyRole)` helper dependency for future RBAC write restrictions (ready for `AUDITOR_READONLY` checks).



### 1.4 Auth Endpoints (`backend/app/modules/auth/`)

Mount under `/api/v1/auth` in `backend/app/main.py`:

| Method & Path | Access | Pydantic Contract & Exact Behavior |
| --- | --- | --- |
| `POST /api/v1/auth/register` | Public (Invite-Gated) | **Req (`RegisterRequest`):** `email: EmailStr`, `full_name` (2..120 chars), `password` (min 8, max 128 chars), `invite_code: str | None = None`, `company_name: str | None = None` (defaults to `f"{full_name}'s Enterprise"`), `state_code: str = "09"`.<br>

<br>**Gate:** Require `settings.allow_public_signup is True` OR (`bool(settings.tester_invite_code)` and `hmac.compare_digest(invite_code or "", settings.tester_invite_code)`). Otherwise raise HTTP `403` (`error_code="INVITE_CODE_REQUIRED"`).<br>

<br>**Tx:** Reject duplicate lowercased email with HTTP `409 EMAIL_ALREADY_EXISTS`. Atomically create `User`, bootstrap a fresh Indian company (28 Tally groups, system ledgers, GST slabs, UQC units, current `Apr–Mar` FY via existing `modules/core/service.py` company bootstrapper), and insert `CompanyMembership(role="OWNER")`. Return HTTP `201` with `AuthTokenResponse` (`access_token`, `token_type="bearer"`, `expires_in_seconds`, `user`, `default_company_id`). |
| `POST /api/v1/auth/login` | Public | **Req (`LoginRequest`):** `email`, `password`.<br>

<br>Normalize email; verify Argon2id hash (run dummy verify if user absent). On failure or `not user.is_active`, return HTTP `401` (`error_code="INVALID_CREDENTIALS"`, `"Invalid email or password."`). Return `AuthTokenResponse`. |
| `POST /api/v1/auth/demo-login` | Public (when enabled) | If `not settings.demo_mode_enabled`, raise HTTP `403 DEMO_MODE_DISABLED`. Look up `demo@ledgerprime.in` (`is_demo_user == True, is_active == True`); if absent, invoke idempotent `seed_demo_data()` on demand. Return `AuthTokenResponse` with `user.is_demo_user == True` and `default_company_id` pointing to *Bharat Hardware & Exports Pvt. Ltd.*. |
| `GET /api/v1/auth/me` | JWT Required | Returns `AuthMeResponse`: `user` (`id`, `email`, `full_name`, `is_demo_user`), `authorized_company_count`, `default_company_id`, `demo_mode_enabled`. |
| `POST /api/v1/auth/demo-reset` | JWT (`is_demo_user` ONLY) | If `not current_user.is_demo_user` or `not settings.demo_mode_enabled`, return HTTP `403 DEMO_RESET_FORBIDDEN`. Protected by 60-second cooldown rate limit (`429`).<br>

<br>**Trigger-Safe Reset Algorithm (Never Drop `audit_logs` or `vouchers` Triggers!):** Inside a transaction, deactivate (`is_active = False`) existing demo companies and their `CompanyMembership` rows for `demo@ledgerprime.in` (appending an archived timestamp suffix to their `name`/`gstin` if needed for unique constraints), then run the synthetic seeder to provision fresh active copies of *Bharat Hardware & Exports Pvt. Ltd.* and *Deccan Precision Components Pvt. Ltd.* linked as `OWNER` to `demo@ledgerprime.in`. Return `DemoResetResponse` (`status="ok"`, `reset_at_utc`, `companies: list[CompanySummary]`, `default_company_id`). |

### 1.5 Closing `F1`, `F11` & CA Compliance Board Scoping

1. **Update `backend/app/core/tenancy.py` (`get_active_company_id`):**


* Signature: `async def get_active_company_id(current_user: User = Depends(get_current_user), x_company_id: int | None = Header(default=None, alias="X-Company-Id"), db: AsyncSession = Depends(get_db)) -> int:`
* When `x_company_id is not None`: query `select(Company.id).join(CompanyMembership, CompanyMembership.company_id == Company.id).where(Company.id == x_company_id, Company.is_active.is_(True), CompanyMembership.user_id == current_user.id, CompanyMembership.is_active.is_(True))`. If `None`, raise HTTP `403` (`error_code="COMPANY_ACCESS_DENIED"`, `"You do not have access to this company."`).
* When `x_company_id is None`: resolve the lowest `Company.id` where `Company.is_active.is_(True)` joined to `CompanyMembership.user_id == current_user.id` and `CompanyMembership.is_active.is_(True)`. If `None`, raise HTTP `403` (`error_code="NO_AUTHORIZED_COMPANY"`).
* **PostgreSQL RLS Session Binding:** Immediately after resolving `cid`, if `db.get_bind().dialect.name == "postgresql"`, execute `await db.execute(text("SELECT set_config('app.current_company_id', :cid, true)"), {"cid": str(cid)})` so every subsequent query inside the transaction is enforced by PostgreSQL RLS.
* **Router Sweep:** Verify every company-scoped router (`ledger`, `inventory`, `invoicing`, `banking`, `tax_india`, `audit`, `automation`, `reporting`, `imports`, and `core` fiscal-year / invoice-template routes) resolves `company_id` exclusively through `Depends(get_active_company_id)`.


2. **Update `GET /api/v1/companies` & `POST /api/v1/companies` (`modules/core/router.py` & `service.py`):**
* Both endpoints MUST inject `current_user: User = Depends(get_current_user)`.
* `GET /api/v1/companies` filters strictly via `JOIN company_memberships ON company_id = companies.id WHERE user_id = current_user.id AND company_memberships.is_active = TRUE AND companies.is_active = TRUE`.
* `POST /api/v1/companies` atomically creates `CompanyMembership(user_id=current_user.id, company_id=new_company.id, role=CompanyRole.OWNER.value)` in the same transaction before committing. (Note: on PostgreSQL with RLS active, set `set_config('app.current_company_id', str(new_company.id), true)` immediately after flushing `new_company.id` so seeding the company's initial groups/ledgers/FY passes RLS cleanly.)


3. **Update `GET /api/v1/tax/india/ca-compliance-board` (`modules/tax_india/router.py` & `ytd_recon_service.py`):**
* Inject `current_user: User = Depends(get_current_user)` and remove the old M7A `TODO(M8-F11)` comment.
* Query ONLY active Indian companies joined to `CompanyMembership(user_id=current_user.id, is_active=True)`.
* **PostgreSQL RLS Compatibility:** Inside the per-company aggregation loop, if `db.get_bind().dialect.name == "postgresql"`, execute `await db.execute(text("SELECT set_config('app.current_company_id', :cid, true)"), {"cid": str(company.id)})` before querying `GstPortalSnapshot`, `Gstr2bRecord`, `Invoice`, `Voucher`, and `TdsDeduction` for that company so RLS never hides authorized multi-company rows.


4. **Explicit Public (No-JWT) Routes:**
* `GET /api/v1/health` (update payload to `{"status": "ok", "version": settings.app_version, "dialect": engine.dialect.name, "demo_mode_enabled": settings.demo_mode_enabled}`)
* `GET /api/v1/tax/india/uqc-codes`
* `GET /api/v1/tax/india/validate-gstin/{gstin}`
* `/api/v1/auth/register`, `/api/v1/auth/login`, `/api/v1/auth/demo-login`



### 1.6 Backward-Compatible Seeder & Test Harness

* **`backend/app/seed/dummy_company.py`:** Idempotently seed two synthetic users alongside *Bharat Hardware & Exports Pvt. Ltd.* and *Deccan Precision Components Pvt. Ltd.*:
1. `demo@ledgerprime.in` (`full_name="Portfolio Demo User"`, `is_demo_user=True`, synthetic password `"DemoPass@2026"`, linked as `OWNER` to both seeded companies).
2. `admin@ledgerprime.in` (`full_name="Local Admin"`, `is_demo_user=False`, synthetic password `"AdminPass@2026"`, linked as `OWNER` to both seeded companies).


* On PostgreSQL with RLS enabled, ensure `dummy_company.py` executes `SELECT set_config('app.current_company_id', :cid, true)` for each company right after creating/fetching it before inserting tenant child rows.


* **`backend/tests/conftest.py`:**
* Update the default authenticated `client` fixture so every existing Milestone 2–7 test automatically gets an `Authorization: Bearer <token>` header for `admin@ledgerprime.in` (linked as `OWNER` to every company seeded in that test DB). If any legacy test creates an extra company directly via ORM (bypassing `POST /api/v1/companies`), attach a `CompanyMembership` for `admin@ledgerprime.in` in that test fixture so 100% of existing tests remain green without mass rewrites.
* Export clean new fixtures: `unauthenticated_client` (no `Authorization` header) and `make_user_and_token(db, email, company_ids, ...)` for explicit `401`/`403` isolation tests.



---

## 2. Milestone 7 & Production Security Hardening

### 2.1 Fernet Secret Encryption (`backend/app/core/crypto.py`)

* Expose `get_fernet() -> Fernet`, `encrypt_secret(plaintext: str) -> str`, and `decrypt_secret(ciphertext: str) -> str`.
* Key source: `settings.field_encryption_key` (`LEDGERPRIME_FIELD_ENCRYPTION_KEY`).
* In `production`: missing or malformed key raises `RuntimeError` at app startup.
* In `development` / `test`: if unset, derive a deterministic 32-byte URL-safe base64 Fernet key from `sha256(settings.secret_key.encode())` and emit a one-time `WARNING` log.


* Wire `encrypt_secret` / `decrypt_secret` into any stored integration credentials (Setu AA / GSP / OCR config in `modules/automation/` or `modules/banking/`). Ensure `GET /api/v1/automation/integrations/status` returns ONLY boolean configured flags + masked hints (e.g., `"configured": true, "key_hint": "••••4f9a"`), NEVER plaintext keys or ciphertext blobs.

### 2.2 PII Redaction, Rate Limiting & Security Headers (`backend/app/core/security.py`)

Register three lightweight ASGI/HTTP middlewares in `backend/app/main.py`:

1. **Security Headers & Strict CORS:**
* Keep `CORSMiddleware` strictly locked to `settings.cors_origins` (parsed from `FRONTEND_ORIGIN`), `allow_credentials=True`, explicit `expose_headers=["Content-Disposition", "Retry-After"]`.
* Security headers middleware attaches to every HTTP response:
* `X-Content-Type-Options: nosniff`
* `X-Frame-Options: DENY`
* `Referrer-Policy: strict-origin-when-cross-origin`
* `Permissions-Policy: camera=(), microphone=(), geolocation=()`




2. **PII & Financial Log Redaction (`redact_sensitive_text(text: str) -> str` + Logging Middleware):**
* Compiled regex scrubbers masking:
* Bearer/JWT tokens (`Bearer\s+[A-Za-z0-9._-]+` → `Bearer [REDACTED]`)
* Cookie / Set-Cookie headers → `[REDACTED]`
* 15-char Indian GSTINs (`\b[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b` → `[REDACTED_GSTIN]`)
* 10-char Indian PANs (`\b[A-Z]{5}[0-9]{4}[A-Z]\b` → `[REDACTED_PAN]`)
* 10–12 digit Indian phone numbers (`(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{9}(?!\d)` → `[REDACTED_PHONE]`)


* Structured request access logger logs method, redacted path/query, status code, latency ms, and user_id — never raw request bodies or bank narrations.


3. **In-Memory Sliding-Window Rate Limiter (Zero Redis):**
* Thread/asyncio-safe `SlidingWindowRateLimiter` storing `collections.deque[float]` timestamps per `(bucket_name, client_key)` (pruning stale keys periodically to bound RAM on 512 MB Render / 8 GB laptop).
* Key resolution: extract client IP cleanly (`X-Forwarded-For` first hop when trusted / `request.client.host`) plus `user_id` when authenticated.
* **Exact Buckets (bypassable only via explicit `RATE_LIMIT_ENABLED=false` in legacy unit tests, enabled and explicitly tested in `test_m8_auth_security_and_hardening.py`):**
* `POST /api/v1/auth/login` & `POST /api/v1/auth/register`: **10 requests / 60s** per IP.
* `POST /api/v1/auth/demo-reset`: **1 request / 60s** per user/IP.
* `POST .../import-csv`, `POST /api/v1/imports/*`, `POST /api/v1/automation/ocr/upload`: **20 requests / 60s** per user/IP.


* On limit breach, return HTTP `429 Too Many Requests` with `Retry-After: <seconds>` header and standard JSON `{"error_code": "RATE_LIMIT_EXCEEDED", "message": "..."}`.
* **Demo-User Upload Cap (Neon 1 GB Storage Protection):** Whenever `current_user.is_demo_user is True`, cap file uploads on `/imports/*`, `/import-csv`, `/ocr/upload`, `/gstr2a/*/import-json`, `/gstr2b/*/import-json`, and `/portal-snapshots/*` at **`MAX_DEMO_UPLOAD_BYTES = 2 * 1024 * 1024` (2 MB)**, returning HTTP `413` (`error_code="DEMO_UPLOAD_LIMIT_EXCEEDED"`).



### 2.3 Milestone 7A / 7B Targeted Security Patches

1. **Bulk Import Zip-Bomb & Cross-Tenant FK Guard (`backend/app/modules/imports/`):**
* Enforce `MAX_IMPORT_BYTES` (5 MB standard / 2 MB demo) BEFORE decompressing.
* In `.xlsx` parser, ALWAYS open with `openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)` inside `try: ... finally: wb.close()`.
* Enforce strict row ceiling `MAX_IMPORT_ROWS = 2500` while iterating `ws.iter_rows(...)` — if row count exceeds 2,500, close workbook immediately and raise HTTP `422 IMPORT_ROW_LIMIT_EXCEEDED` (prevents XML zip-bomb RAM exhaustion).
* Inside `commit_import`: explicitly verify every resolved FK (`ledger_id`, `unit_id`, `godown_id`, `tax_slab_id`, `group_id`) has `entity.company_id == company_id` (if a caller passes a numeric ID or tampered mapping pointing to another tenant's entity, abort with HTTP `403` / `422` and zero writes).


2. **Visual Invoice Logo SVG XSS Guard (`backend/app/modules/core/schemas.py` & `TaxInvoicePrintView.tsx`):**
* In `InvoiceTemplateConfig.logo_data_url` validator: strip whitespace and strictly require prefix in `("data:image/png;base64,", "data:image/jpeg;base64,", "data:image/webp;base64,")`. Explicitly reject `data:image/svg+xml` (and all other MIME types/URLs) with HTTP `422`. Validate decoded base64 size `<= 153600` bytes (150 KB).
* Inspect `frontend/src/features/vouchers/TaxInvoicePrintView.tsx` and `InvoiceStudioView.tsx`: guarantee logos render strictly via `<img src={logoDataUrl} alt="..." />` (never `dangerouslySetInnerHTML`).


3. **M7A Export Sanitization Audit (`backend/app/modules/reporting/excel_exporter.py`):**
* Audit every string cell assignment across `build_xlsx_workbook` and `build_csv_bytes` (including letterhead rows, dynamic column headers, and row values across Columnar Register, Audit Pack, YTD Recon, and GSTR-9/9C) to confirm 100% pass through `sanitize_csv_cell(val, is_numeric=False)` neutralizing leading `=`, `+`, `-`, `@`, `|`, `\t`, `\r`, `\n`.



---

## 3. Neon PostgreSQL Engine Upgrade, RLS Migration & Encrypted Backup CLI

### 3.1 Async Engine Upgrade (`backend/app/core/database.py`)

Update `build_async_engine(database_url: str, *, echo: bool = False)` while keeping SQLite WAL + `BEGIN IMMEDIATE` behavior 100% intact:

* **URL Normalizer (`normalize_database_url(url: str) -> str`):**
* If `url.startswith("postgres://")`: replace prefix with `"postgresql+psycopg://"`.
* If `url.startswith("postgresql://")`: replace prefix with `"postgresql+psycopg://"`.
* Preserve query parameters (including Neon's `?sslmode=require` and `channel_binding=require`).


* **PostgreSQL Pool Config:**
* `pool_size=5`, `max_overflow=10`, `pool_pre_ping=True`, `pool_recycle=300` (prevents stale closed-SSL disconnects when Neon scales to zero after inactivity).


* **SQLite Config:** Unchanged (`timeout=5.0`, `isolation_level=None`, `busy_timeout=5000`, `WAL`, `synchronous=FULL`, `foreign_keys=ON`, `BEGIN DEFERRED` / `BEGIN IMMEDIATE`).



### 3.2 PostgreSQL Row-Level Security (RLS) Migration (`m8_postgres_rls_and_indexes`)

Create a new Alembic revision guarded at the top of `upgrade()` and `downgrade()` with:

```python
bind = op.get_bind()
if bind.dialect.name != "postgresql":
    return

```

On PostgreSQL, inspect actual table schemas in `backend/app/models/` and apply RLS across all 25 tenant tables:

* **Direct `company_id` Tables** (verify exact table names in models: `fiscal_years`, `account_groups`, `ledgers`, `vouchers`, `audit_logs`, `units`, `godowns`, `items`, `inventory_lots` / `stock_batches`, `stock_movements`, `invoices`, `bank_accounts`, `bank_statement_lines`, `reconciliation_matches`, `gstr2b_records`, `gstr2a_records`, `gst_portal_snapshots`, `tds_sections`, `tds_deductions`, `categorization_rules`, `recurring_templates`, `ocr_documents`, `import_mapping_presets`):
```sql
ALTER TABLE <table> ENABLE ROW LEVEL SECURITY;
ALTER TABLE <table> FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON <table>;
CREATE POLICY tenant_isolation ON <table>
  USING (company_id = NULLIF(current_setting('app.current_company_id', true), '')::bigint)
  WITH CHECK (company_id = NULLIF(current_setting('app.current_company_id', true), '')::bigint);

```


* **Child Tables Without Direct `company_id` Column** (e.g., `voucher_lines` via `vouchers.id`, `invoice_lines` via `invoices.id`, and any other child table lacking a direct `company_id` column after inspecting `models/`):
```sql
ALTER TABLE <child_table> ENABLE ROW LEVEL SECURITY;
ALTER TABLE <child_table> FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON <child_table>;
CREATE POLICY tenant_isolation ON <child_table>
  USING (
    EXISTS (
      SELECT 1 FROM <parent_table> p
      WHERE p.id = <child_table>.<parent_fk>
        AND p.company_id = NULLIF(current_setting('app.current_company_id', true), '')::bigint
    )
  )
  WITH CHECK (
    EXISTS (
      SELECT 1 FROM <parent_table> p
      WHERE p.id = <child_table>.<parent_fk>
        AND p.company_id = NULLIF(current_setting('app.current_company_id', true), '')::bigint
    )
  );

```


* Keep global/auth lookup tables (`users`, `companies`, `company_memberships`, `alembic_version`) outside `app.current_company_id` RLS so login, registration, and membership lookups execute cleanly before tenant binding.
* Implement a complete `downgrade()` dropping every `tenant_isolation` policy and disabling RLS on PostgreSQL.

### 3.3 MCA Rule 3(5) Encrypted Backup & Restore CLI (`backend/scripts/encrypted_backup.py`)

Standalone CLI runnable via `python -m scripts.encrypted_backup` or `python scripts/encrypted_backup.py`:

* **Arguments (`argparse`):**
* `--backup`: creates a timestamped encrypted archive inside `--output-dir` (default `./backups`), reading `--database-url` (defaults to `DATABASE_URL` env) and `--key` (defaults to `BACKUP_ENCRYPTION_KEY` or `LEDGERPRIME_FIELD_ENCRYPTION_KEY`).
* `--restore <encrypted_file> --target <output_path_or_pg_url>`: verifies SHA-256 checksum sidecar (`.sha256`), decrypts via `Fernet`, decompresses `gzip`, and restores cleanly.


* **Engine Handling:**
* **SQLite:** Uses Python's online `sqlite3.connect(src).backup(sqlite3.connect(tmp_path))` API (safe during active WAL writes; NEVER raw `shutil.copy`). Compresses `tmp_path` with `gzip`, encrypts bytes with `Fernet`, writes `<name>.sqlite.gz.enc` (`chmod 0o600`) and `<name>.sqlite.gz.enc.sha256`, and securely removes temp files in `finally`. On `--restore`, verifies `.sha256`, decrypts, gunzips into `--target`, and executes `PRAGMA integrity_check;` asserting `"ok"`.
* **PostgreSQL:** Invokes `pg_dump --format=custom --no-owner --no-privileges <pg_url>` via `subprocess.run(..., check=True)` (stripping `+psycopg` from SQLAlchemy URL), compresses via `gzip`, encrypts via `Fernet`, writes `.pgdump.gz.enc` + `.sha256`. On `--restore`, decrypts, gunzips, and restores via `pg_restore` (or writes clean `.pgdump` file if `--target` is a local file path).


* Exit non-zero with clear stderr message on missing key, corrupted checksum, or wrong Fernet key (`InvalidToken`).

---

## 4. Frontend Auth Gate, 1-Click Portfolio Demo, Cold-Start Wake-Up & API Base URL

All frontend work MUST strictly use semantic tokens from `DESIGN_SYSTEM.md` (zero raw hex colors), React 19.3 (no `forwardRef`), and `lucide-react` icons.

### 4.1 Centralized Production API Base URL & Auth Fetch Interceptor

* **Create `frontend/src/lib/auth.ts`:**
* Export `API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '')` and helper `apiUrl(path: string): string` (`${API_BASE_URL}${path}`).
* Token persistence in `localStorage` (`lp_auth_token_v1`) + `getAuthToken()`, `setAuthToken()`, `clearAuthToken()`.
* Lightweight event emitter (`onUnauthorized(cb)` / `emitUnauthorized()`) triggered whenever any API request receives HTTP `401` (except `/api/v1/auth/login` or `/register` form submissions), clearing stale tokens and returning the user cleanly to `AuthPage` with zero infinite retry loops.


* **Update `frontend/src/lib/api.ts` and ALL `frontend/src/api/*.ts` files (`bankingApi.ts`, `gstInventory.ts`, `automation.ts`, `reporting.ts`, `imports.ts`):**
* Route EVERY `fetch(...)` (JSON, multipart `FormData`, and binary Blob downloads) through `apiUrl(...)` and attach `Authorization: Bearer ${token}` when present.
* Ensure TanStack Query `QueryClient` default `retry` skips retrying on `401` and `403` errors.


* **Create `frontend/src/hooks/useAuth.ts`:**
* React context (`AuthProvider` + `useAuth()`) exposing `user`, `isAuthenticated`, `isLoading`, `login()`, `register()`, `demoLogin()`, `resetDemo()`, and `logout()`.
* On mount, if a stored token exists, call `GET /api/v1/auth/me` to hydrate `user`; on `401`, clear token and show `AuthPage`. On `logout()` or `resetDemo()`, clear TanStack Query cache (`queryClient.clear()`) and reset active company selection cleanly.



### 4.2 Crisp Fintech Auth & Portfolio Landing Screen (`frontend/src/features/auth/AuthPage.tsx`)

* **Visual Layout (`1440×900` Split / `390×844` Single-Column Stack):**
* Left / Top Panel: LedgerPrime brand mark, concise positioning (*"Double-Entry Accounting, GST/TDS Compliance & MCA Audit Trail — Domestic India Edition"*), and 3 compact feature highlights using semantic tokens (`--bg-surface`, `--border-subtle`, `--text-muted`).
* **Silent Render Cold-Start Wake-Up Banner:** On mount, fire `GET /api/v1/health` (polling gently every 4s if timed out / 502 / 503 during Render wake-up). If the first response takes `> 2.5s`, display a calm non-alarming status pill (`--status-warning-bg`, `Clock` icon: *"Waking up cloud API server (~45s on free tier)..."*). The instant `/api/v1/health` returns `200 OK`, flip to green (`--status-success-bg`, `CheckCircle2` icon: *"API Online"*).
* **Primary Hero CTA (when `demo_mode_enabled` is true):** Full-width `--accent-primary` button **`Launch Interactive Demo (No Sign-Up)`** calling `POST /api/v1/auth/demo-login`, landing straight inside *Bharat Hardware & Exports Pvt. Ltd.* (FY 2026–27).
* **Secondary Auth Card Tabs:**
* **Sign In:** Email + Password inputs (`--control-h`, `--border-input`) + Submit button + inline `--status-danger` error alert.
* **Tester Sign-Up:** Full Name, Email, Password (min 8 chars), Starter Company Name, GST State selector, and Invite Code input + Submit button calling `POST /api/v1/auth/register`.


* Include Light/Dark theme toggle in top-right corner of `AuthPage` so both themes work cleanly pre-login.



### 4.3 Interactive Demo Top Banner & Sign-Out Controls (`AppShell.tsx` & `App.tsx`)

* **Auth Gate (`App.tsx`):** Wrap app in `<AuthProvider>`. Render a calm loading shell while `/auth/me` resolves; render `<AuthPage/>` when unauthenticated; render `<AppShell>` + workspace routes when authenticated.
* **Interactive Demo Banner (`AppShell.tsx`):**
* Rendered ONLY when `user?.is_demo_user === true` (dismissible for the current session via close button).
* Slim bar using semantic tokens (`--bg-muted`, `--border-subtle`, `--text-primary`):
* Label: **`Interactive Portfolio Demo · Synthetic FY 2026–27 Data`**
* 3 clickable quick-try shortcut chips: **`F8 GST Invoice`** (navigates to New Sale), **`Alt+Q Edit Log`** (navigates to Audit Trail), **`Ctrl+E Excel`** (navigates to Columnar Register).
* **`Reset Demo`** button calling `POST /api/v1/auth/demo-reset` with inline confirmation/loading state and refreshing all queries.




* **User Menu / Sign Out (`AppShell.tsx`):**
* Show signed-in user badge (`full_name` / `email` truncated cleanly) + explicit **`Sign Out`** button (`LogOut` icon) in the topbar/sidebar footer.



---

## 5. Deployment Manifests & Step-by-Step Guide

### 5.1 Render Blueprint (`backend/render.yaml`)

Create `backend/render.yaml` defining the `ledgerprime-api` Python Web Service:

* `rootDir: backend` (or relative config matching Render repo root)
* `buildCommand: pip install -r requirements.txt && alembic upgrade head && python -m app.seed.dummy_company`
* `startCommand: uvicorn app.main:app --host 0.0.0.0 --port $PORT`
* `healthCheckPath: /api/v1/health`
* `plan: free`
* Explicit `envVars` placeholders (`sync: false` for secrets): `APP_ENV=production`, `DATABASE_URL`, `SECRET_KEY`, `LEDGERPRIME_FIELD_ENCRYPTION_KEY`, `FRONTEND_ORIGIN`, `ALLOW_PUBLIC_SIGNUP=false`, `TESTER_INVITE_CODE`, `DEMO_MODE_ENABLED=true`.

### 5.2 Cloudflare Pages SPA Routing (`frontend/public/_redirects`)

Create `frontend/public/_redirects` containing exactly:

```text
/* /index.html 200

```

Ensures hard refreshes on `/invoices`, `/tax`, `/audit-trail`, `/automation`, `/columnar-register`, `/cleanup-radar`, `/imports`, and `/invoice-studio` serve `index.html` cleanly without HTTP `404`.

### 5.3 Operations & Launch Guide (`DEPLOYMENT.md`)

Write a concise, copy-paste-ready `DEPLOYMENT.md` at repository root covering both paths:

1. **Cloud Deployment (₹0/mo, No Card Required):**
* **Neon PostgreSQL:** Create project (`ap-southeast-1` / closest India region), copy pooled/direct `DATABASE_URL`, generate strong secrets (`python3 -c "import secrets; print(secrets.token_urlsafe(48))"` and `python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`).
* **F2-Verify Live Neon Gate:** Exact terminal command running `alembic upgrade head` and `TEST_POSTGRES_URL="..." pytest tests/test_m8_auth_security_and_hardening.py -m postgres -v` against Neon to verify native PL/pgSQL `audit_logs` / `vouchers` triggers and RLS isolation live.
* **Render Free Web Service:** Connect GitHub repo, set Root Directory `backend`, Build/Start commands, Health Check `/api/v1/health`, all env vars, and verify `curl https://<render-app>[.onrender.com/api/v1/health](https://.onrender.com/api/v1/health)`.
* **Cloudflare Pages:** Connect GitHub repo, Root Directory `frontend`, Build Command `npm run build`, Build Output `dist`, set `VITE_API_BASE_URL=https://<render-app>.onrender.com` (and update Render's `FRONTEND_ORIGIN` to the exact Pages URL).
* **Optional Custom Domain DNS:** Exact CNAME records for `ledgerprime.yourdomain.in` (Cloudflare Pages) and `api.ledgerprime.yourdomain.in` (Render custom domain).


2. **Private Local Offline Deployment (Linux Mint `systemd` + SQLite):**
* Exact `~/.config/systemd/user/ledgerprime-api.service` unit bound strictly to `127.0.0.1:8000` (never `0.0.0.0`).
* File permission hardening commands: `chmod 600 backend/.env backend/ledgerprime.db* && chmod 700 backend/uploads backups`.
* Exact `systemd` timer (or `crontab`) running `backend/scripts/encrypted_backup.py --backup` daily with 8-year MCA Rule 3(5) retention guidance.



---

## 6. Comprehensive Security, Auth & Backup Pytest Suite (`backend/tests/test_m8_auth_security_and_hardening.py`)

Register `@pytest.mark.postgres` in `backend/pyproject.toml` (`markers = ["postgres: requires live TEST_POSTGRES_URL"]`).

### Mandatory Test Cases & Exact Assertions

1. **`test_unauthenticated_requests_rejected_401` (`F11`):**
* Using `unauthenticated_client`, assert `GET /api/v1/companies`, `GET /api/v1/vouchers`, `GET /api/v1/reports/trial-balance`, and `GET /api/v1/tax/india/ca-compliance-board` ALL return HTTP `401`.
* Assert public endpoints `GET /api/v1/health` (returns `status == "ok"` and `"demo_mode_enabled"` key), `GET /api/v1/tax/india/uqc-codes`, and `GET /api/v1/tax/india/validate-gstin/09AAACT8001A1Z5` return HTTP `200` without a Bearer token.


2. **`test_cross_tenant_idor_blocked_403_and_ca_board_scoping` (`F1`):**
* Create User A (member of Company A only) and User B (member of Company B only).
* Using User A's Bearer token:
* `GET /api/v1/vouchers` with header `X-Company-Id: <Company B>` returns HTTP `403` with `error_code == "COMPANY_ACCESS_DENIED"`.
* `GET /api/v1/companies` returns ONLY Company A (`Company B.id not in returned_ids`).
* `GET /api/v1/tax/india/ca-compliance-board` returns ONLY Company A (`Company B.id not in returned_ids`).




3. **`test_invite_gated_register_demo_login_and_demo_reset`:**
* With `allow_public_signup=False` and `tester_invite_code="TEST2026"`:
* `POST /api/v1/auth/register` without `invite_code` (or wrong code) returns HTTP `403` (`INVITE_CODE_REQUIRED`).
* `POST /api/v1/auth/register` with `invite_code="TEST2026"` returns HTTP `201`, mints a valid JWT, creates a starter Indian company linked as `OWNER`, and `GET /api/v1/auth/me` returns `authorized_company_count == 1`.


* `POST /api/v1/auth/login` with wrong password returns HTTP `401`; with correct password returns HTTP `200` + JWT.
* `POST /api/v1/auth/demo-login` returns HTTP `200` with `user.is_demo_user is True`, and the token cleanly reads *Bharat Hardware* via `/api/v1/companies`.
* `POST /api/v1/auth/demo-reset` with a non-demo user token returns HTTP `403`; with demo user token returns HTTP `200` and provisions fresh active demo companies cleanly without tripping `audit_logs` immutability triggers.


4. **`test_m7_security_guards_crypto_redaction_and_rate_limits`:**
* **SVG XSS Guard:** `PUT /api/v1/companies/current/invoice-template` with `logo_data_url="data:image/svg+xml;base64,PHN2Zz48c2NyaXB0PmFsZXJ0KDEpPC9zY3JpcHQ+PC9zdmc+"` returns HTTP `422`.
* **Bulk Import Cross-Tenant Guard & Row Cap:** Attempting to commit a bulk import referencing a foreign company's ledger ID fails with HTTP `403`/`422` and zero writes; uploading a CSV/XLSX with `> 2,500` rows returns HTTP `422`.
* **Fernet Crypto & Log Redaction:** `decrypt_secret(encrypt_secret("setu-live-secret-123")) == "setu-live-secret-123"`; `redact_sensitive_text("Bearer eyJabc.def.ghi GSTIN 09AAACT8001A1Z5 PAN AAACT8001A phone 9876543210")` contains ZERO occurrences of the raw token, GSTIN, PAN, or phone number.
* **Rate Limit & Security Headers:** Assert responses include `X-Content-Type-Options: nosniff` and `X-Frame-Options: DENY`; assert exceeding the `/api/v1/auth/login` sliding window returns HTTP `429` with `Retry-After` header.
* **Demo Upload Cap:** Assert a `> 2 MB` upload authenticated as `demo@ledgerprime.in` returns HTTP `413`.


5. **`test_encrypted_backup_and_restore_roundtrip`:**
* Invoke `encrypted_backup.py` backup function/CLI against a temporary SQLite DB seeded with companies/vouchers into `tmp_path`.
* Assert `.sqlite.gz.enc` and `.sha256` files are created and ciphertext does NOT contain plaintext SQLite magic bytes (`b"SQLite format 3"`).
* Assert restoring with a wrong Fernet key fails cleanly (non-zero / raises `InvalidToken`).
* Assert restoring with the valid key produces a valid SQLite DB passing `PRAGMA integrity_check == "ok"` with identical `companies` and `vouchers` row counts.


6. **`test_postgres_triggers_and_rls_live_parity` (`@pytest.mark.postgres`):**
* Skip cleanly (`pytest.skip("TEST_POSTGRES_URL not set")`) when `os.getenv("TEST_POSTGRES_URL")` is unset.
* When `TEST_POSTGRES_URL` is provided:
1. Run Alembic migrations to `head` against the Neon test database.
2. Prove direct SQL `UPDATE audit_logs SET edit_reason = 'tampered'` raises a PostgreSQL exception containing `MCA Rule 3(1)`.
3. Prove direct SQL `UPDATE vouchers SET narration = 'tampered'` on a `POSTED` voucher without incrementing `version_seq` raises the V2 immutability PostgreSQL exception.
4. Prove PostgreSQL RLS enforces `app.current_company_id`: with `set_config('app.current_company_id', str(company_a_id), true)`, `SELECT id FROM vouchers WHERE company_id = :company_b_id` returns **0 rows**.





---

## 7. Exact Verification Commands, Audit Targets, Visual QA Gate #3 & Handoff

### 7.1 Backend Verification Commands (Must Pass 100%)

```bash
cd backend
source .venv/bin/activate
alembic upgrade head
alembic downgrade -1
alembic upgrade head
python -m app.seed.dummy_company
pytest tests/test_m8_auth_security_and_hardening.py -v
pytest tests/ -v

# Encrypted Backup & Restore CLI Smoke Test
mkdir -p /tmp/lp_backup_test
BACKUP_ENCRYPTION_KEY=$(python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")
python scripts/encrypted_backup.py --backup --database-url sqlite+aiosqlite:///./ledgerprime.db --output-dir /tmp/lp_backup_test --key "$BACKUP_ENCRYPTION_KEY"
ENC_FILE=$(ls /tmp/lp_backup_test/*.sqlite.gz.enc | head -n 1)
python scripts/encrypted_backup.py --restore "$ENC_FILE" --target /tmp/lp_backup_test/restored.db --key "$BACKUP_ENCRYPTION_KEY"
rm -rf /tmp/lp_backup_test
deactivate

```

### 7.2 Frontend Verification Commands (Must Pass 0 Errors, 0 Warnings)

```bash
cd frontend
npx eslint . -f json --max-warnings 0
npx tsc --noEmit
npm run build

```

### 7.3 Post-Build Dual-Vendor Security Audit Targets (Step 8.3)

Before deploying to Neon + Render + Cloudflare Pages, pass these 4 sanitized files through **AWS Quick Plus (Smart Mode)** and **Gemini 4 Carbon** to confirm zero JWT/ACL/zip-bomb loopholes:

1. `backend/app/core/auth.py`
2. `backend/app/core/tenancy.py`
3. `backend/app/modules/auth/service.py`
4. `backend/app/modules/imports/service.py`

### 7.4 Final Visual QA Gate #3 Checklist (`1440×900` Desktop & `390×844` Mobile · Light & Dark)

Capture local screenshots (strictly synthetic data, inside gitignored `qa-screenshots/`) and verify zero horizontal overflow, WCAG contrast, and semantic tokens across:

1. **`AuthPage` (Login / Tester Sign-Up / 1-Click Demo CTA + `/health` status pill)**
2. **Dashboard with Dismissible Interactive Demo Banner + Reset Demo button**
3. **Columnar Register (`F8`)** (verifying zero header/cell text overlap + sticky left column scroll shadow)
4. **Pre-Close Cleanup Radar & Visual Invoice Studio (UPI QR)**
5. **`390×844` Owner Pocket Brief** (single-column cards, `>= 44px` tap targets, zero page-level horizontal scroll)



### 7.5 Failure Cap & `TASK_STATE.md` Handoff

* **2-Strike Error Cap:** If any migration, pytest, backup drill, ESLint, or TypeScript build fails, attempt at most 2 targeted fixes. If still failing after 2 attempts, STOP immediately and log the failing command, involved file paths, and full traceback into `ERROR_LOG.md`.


* **On Success — Update `TASK_STATE.md`:** Append a **Milestone 8 Built** section containing:
1. Complete list of created/modified files.
2. Exact Alembic round-trip result, full `pytest tests/ -v` pass count, encrypted backup/restore result, and frontend `eslint` / `tsc` / `vite build` output summary.
3. **Beginner Architecture Summary:** Plain-English walkthrough tracing how a browser request flows through `AuthPage` → `Authorization: Bearer` JWT → `get_current_user` → `CompanyMembership` ACL (`F1`/`F11`) → PostgreSQL `set_config('app.current_company_id')` RLS → security/redaction/rate-limit middleware → encrypted MCA Rule 3(5) backup CLI.
4. **Status:** `Milestone 8 Built — Ready for Dual-Vendor Security Audit, Visual QA Gate #3 & Neon/Render/Cloudflare Cloud Launch`.
