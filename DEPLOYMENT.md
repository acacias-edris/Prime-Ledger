# LedgerPrime — Operations & Launch Guide

LedgerPrime supports two production modes:
1. **Free-Tier Cloud Hosting (₹0/month, no credit card):** Neon PostgreSQL + Render Web Service + Cloudflare Pages.
2. **Private Local Offline Mode (Linux Mint / Ubuntu):** `systemd` user daemon bound strictly to `127.0.0.1:8000` with SQLite WAL + automated Fernet-encrypted backups.

---

## 1. Free-Tier Cloud Deployment (Neon + Render + Cloudflare Pages)

### 1.1 Generate Strong Production Secrets
Run locally (never commit the output):

```bash
# JWT signing key (>=32 chars)
python3 -c "import secrets; print(secrets.token_urlsafe(48))"

# Fernet field & backup encryption key (32-byte URL-safe base64)
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### 1.2 Provision Neon PostgreSQL (`ap-southeast-1` Singapore)
1. Create a free project in **Neon** (`ap-southeast-1`, nearest region to India).
2. Copy the PostgreSQL connection string (`postgresql://...sslmode=require`). Notice `app/core/database.py` normalizes `postgres://` and `postgresql://` automatically to `postgresql+psycopg://`.

### 1.3 Live Neon Gate Verification (`@pytest.mark.postgres`)
Verify native PL/pgSQL `audit_logs` / `vouchers` MCA immutability triggers and PostgreSQL Row-Level Security (`29` tenant tables) directly against your Neon database before opening public traffic:

```bash
cd backend
source .venv/bin/activate
DATABASE_URL="postgresql://USER:PASSWORD@HOST/ledgerprime?sslmode=require" alembic upgrade head
TEST_POSTGRES_URL="postgresql://USER:PASSWORD@HOST/ledgerprime?sslmode=require" pytest tests/test_m8_auth_security_and_hardening.py -m postgres -v
deactivate
```

Expected: `1 passed` (confirms MCA Rule 3(1) trigger blocks `UPDATE audit_logs`, V2 trigger blocks unversioned `POSTED` voucher mutation, and `app.current_company_id` RLS isolates cross-tenant rows).

### 1.4 Deploy FastAPI Backend on Render (Free Web Service)
1. Connect this GitHub repository in **Render** -> *New Blueprint* (or *New Web Service*).
2. Set **Root Directory** to `backend` (matches `backend/render.yaml`).
3. **Build Command:**
   ```bash
   pip install -r requirements.txt && alembic upgrade head && python -m app.seed.dummy_company
   ```
4. **Start Command:**
   ```bash
   uvicorn app.main:app --host 0.0.0.0 --port $PORT
   ```
5. **Health Check Path:** `/api/v1/health`
6. Set Environment Variables:
   - `APP_ENV=production`
   - `DATABASE_URL=<Neon connection string>`
   - `SECRET_KEY=<generated token_urlsafe>`
   - `LEDGERPRIME_FIELD_ENCRYPTION_KEY=<generated Fernet key>`
   - `FRONTEND_ORIGIN=https://<your-pages-project>.pages.dev`
   - `ALLOW_PUBLIC_SIGNUP=false`
   - `TESTER_INVITE_CODE=<private beta invite code>`
   - `DEMO_MODE_ENABLED=true`
7. Verify health:
   ```bash
   curl -s https://<render-app>.onrender.com/api/v1/health
   ```

### 1.5 Deploy React Frontend on Cloudflare Pages
1. Connect the GitHub repository in **Cloudflare Pages**.
2. Configure build settings:
   - **Root Directory:** `frontend`
   - **Build Command:** `npm run build`
   - **Build Output Directory:** `dist`
3. Add Environment Variable:
   - `VITE_API_BASE_URL=https://<render-app>.onrender.com`
4. Notice `frontend/public/_redirects` (`/* /index.html 200`) ensures hard refreshes on `/invoices`, `/tax`, `/audit-trail`, `/automation`, `/columnar-register`, `/cleanup-radar`, `/bulk-import`, and `/invoice-studio` serve `index.html` cleanly without `404`.
5. Update `FRONTEND_ORIGIN` on Render to include your exact Cloudflare Pages URL (comma-separated if testing multiple origins, no `*`).

### 1.6 Optional Custom Domain DNS
- **Frontend (`ledgerprime.yourdomain.in`):** Add `CNAME` record `ledgerprime` -> `<your-pages-project>.pages.dev` in Cloudflare DNS (Proxied).
- **Backend (`api.ledgerprime.yourdomain.in`):** Add Custom Domain in Render, then add `CNAME` record `api.ledgerprime` -> `<render-app>.onrender.com`.
- Update `VITE_API_BASE_URL=https://api.ledgerprime.yourdomain.in` in Cloudflare Pages and `FRONTEND_ORIGIN=https://ledgerprime.yourdomain.in` in Render.

---

## 2. Private Local Offline Deployment (Linux Mint `systemd` + SQLite)

### 2.1 File Permission Hardening
Restrict `.env`, SQLite WAL database files, OCR upload attachments, and backup archives to the owning Linux user only:

```bash
cd /home/$USER/projects/ledgerprime
chmod 600 backend/.env backend/ledgerprime.db*
mkdir -p backend/uploads backups
chmod 700 backend/uploads backups
```

### 2.2 User `systemd` Service (Localhost-Only `127.0.0.1:8000`)
Create `~/.config/systemd/user/ledgerprime-api.service`:

```ini
[Unit]
Description=LedgerPrime Local Accounting API
After=network.target

[Service]
Type=simple
WorkingDirectory=%h/projects/ledgerprime/backend
ExecStart=%h/projects/ledgerprime/backend/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
```

Enable and start (bound strictly to `127.0.0.1`, never `0.0.0.0`):

```bash
systemctl --user daemon-reload
systemctl --user enable --now ledgerprime-api.service
systemctl --user status ledgerprime-api.service
```

### 2.3 Daily MCA Rule 3(5) Encrypted Backup (`systemd` Timer)
Create `~/.config/systemd/user/ledgerprime-backup.service`:

```ini
[Unit]
Description=LedgerPrime Encrypted Daily Backup

[Service]
Type=oneshot
WorkingDirectory=%h/projects/ledgerprime/backend
EnvironmentFile=%h/projects/ledgerprime/backend/.env
ExecStart=%h/projects/ledgerprime/backend/.venv/bin/python scripts/encrypted_backup.py --backup --database-url sqlite+aiosqlite:///./ledgerprime.db --output-dir %h/projects/ledgerprime/backups
```

Create `~/.config/systemd/user/ledgerprime-backup.timer`:

```ini
[Unit]
Description=Run LedgerPrime Encrypted Backup Daily (MCA Rule 3(5))

[Timer]
OnCalendar=*-*-* 22:30:00
Persistent=true

[Install]
WantedBy=timers.target
```

Activate the daily timer and retain backups for **8 financial years** (MCA Companies Accounts Rules 2014 Rule 3(5)):

```bash
systemctl --user daemon-reload
systemctl --user enable --now ledgerprime-backup.timer
```

Manual backup & verified restore test:

```bash
cd backend && source .venv/bin/activate
python scripts/encrypted_backup.py --backup --database-url sqlite+aiosqlite:///./ledgerprime.db --output-dir /tmp/lp_backup_test
python scripts/encrypted_backup.py --restore /tmp/lp_backup_test/*.sqlite.gz.enc --target /tmp/lp_backup_test/restored.db
```
