#!/usr/bin/env python3
"""
LedgerPrime MCA Rule 3(5) Encrypted Backup & Restore CLI.

Supports:
  - Online SQLite WAL backup via sqlite3.Connection.backup()
  - PostgreSQL logical custom-format backup via pg_dump / pg_restore
  - Gzip compression + Fernet symmetric encryption + SHA-256 checksum sidecars

Examples:
  python scripts/encrypted_backup.py --backup --database-url sqlite+aiosqlite:///./ledgerprime.db --output-dir ./backups
  python scripts/encrypted_backup.py --restore ./backups/ledgerprime_20261207T150000Z.sqlite.gz.enc --target ./restored.db
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from urllib.parse import unquote, urlparse

from cryptography.fernet import Fernet, InvalidToken


class BackupError(RuntimeError):
    """Raised on backup/restore validation, checksum, or decryption errors."""


def _resolve_fernet(raw_key: str | None) -> Fernet:
    key_str = (
        raw_key
        or os.getenv("BACKUP_ENCRYPTION_KEY")
        or os.getenv("LEDGERPRIME_FIELD_ENCRYPTION_KEY")
        or ""
    ).strip()
    if not key_str:
        raise BackupError(
            "Missing encryption key. Pass --key or set BACKUP_ENCRYPTION_KEY / LEDGERPRIME_FIELD_ENCRYPTION_KEY."
        )
    try:
        return Fernet(key_str.encode("utf-8"))
    except Exception as exc:
        raise BackupError(
            "Invalid Fernet encryption key; expected 32-byte URL-safe base64 key."
        ) from exc


def _is_postgres_url(url: str) -> bool:
    low = url.strip().lower()
    return low.startswith("postgres://") or low.startswith("postgresql")


def _strip_sqlalchemy_driver(url: str) -> str:
    cleaned = url.strip()
    for prefix in (
        "postgresql+psycopg://",
        "postgresql+asyncpg://",
        "postgres+psycopg://",
    ):
        if cleaned.startswith(prefix):
            return "postgresql://" + cleaned[len(prefix) :]
    if cleaned.startswith("postgres://"):
        return "postgresql://" + cleaned[len("postgres://") :]
    return cleaned


def _resolve_sqlite_path(database_url: str) -> Path:
    raw = database_url.strip()
    if "://" not in raw:
        return Path(raw).resolve()

    parsed = urlparse(raw)
    if not parsed.scheme.startswith("sqlite"):
        raise BackupError(f"Unsupported database scheme in URL: {parsed.scheme}")

    # Handle sqlite+aiosqlite:///./ledgerprime.db and sqlite+aiosqlite:////abs/path.db
    raw_after_scheme = raw.split("://", 1)[1]
    if raw_after_scheme.startswith("/"):
        # Standard SQLAlchemy sqlite:///<relative_or_abs>
        path_part = unquote(raw_after_scheme[1:])
    else:
        path_part = unquote(raw_after_scheme)

    if not path_part or path_part == ":memory:":
        raise BackupError("In-memory SQLite databases cannot be backed up via file path.")
    return Path(path_part).resolve()


def _write_sha256_sidecar(enc_path: Path, data: bytes) -> Path:
    digest = hashlib.sha256(data).hexdigest()
    sha_path = Path(f"{enc_path}.sha256")
    sha_path.write_text(f"{digest}  {enc_path.name}\n", encoding="utf-8")
    os.chmod(sha_path, 0o600)
    return sha_path


def _verify_sha256_sidecar(enc_path: Path, data: bytes) -> None:
    sha_path = Path(f"{enc_path}.sha256")
    if not sha_path.exists():
        raise BackupError(f"Missing SHA-256 checksum sidecar: {sha_path}")
    raw_line = sha_path.read_text(encoding="utf-8").strip()
    expected = raw_line.split()[0].lower() if raw_line else ""
    if len(expected) != 64:
        raise BackupError(f"Malformed SHA-256 checksum sidecar: {sha_path}")
    actual = hashlib.sha256(data).hexdigest().lower()
    if actual != expected:
        raise BackupError(
            f"SHA-256 checksum mismatch for {enc_path.name}: expected {expected}, got {actual}"
        )


def backup_database(
    *,
    database_url: str,
    output_dir: str | Path,
    key: str | None = None,
) -> tuple[Path, Path]:
    """Creates a gzip-compressed, Fernet-encrypted backup and .sha256 sidecar."""
    fernet = _resolve_fernet(key)
    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    if _is_postgres_url(database_url):
        pg_url = _strip_sqlalchemy_driver(database_url)
        try:
            proc = subprocess.run(
                [
                    "pg_dump",
                    "--format=custom",
                    "--no-owner",
                    "--no-privileges",
                    pg_url,
                ],
                check=True,
                capture_output=True,
            )
        except FileNotFoundError as exc:
            raise BackupError("pg_dump binary not found on PATH.") from exc
        except subprocess.CalledProcessError as exc:
            err = exc.stderr.decode("utf-8", errors="replace").strip()
            raise BackupError(f"pg_dump failed: {err}") from exc

        gz_bytes = gzip.compress(proc.stdout, compresslevel=6)
        enc_bytes = fernet.encrypt(gz_bytes)
        enc_path = out_dir / f"ledgerprime_{ts}.pgdump.gz.enc"
        enc_path.write_bytes(enc_bytes)
        os.chmod(enc_path, 0o600)
        sha_path = _write_sha256_sidecar(enc_path, enc_bytes)
        return enc_path, sha_path

    src_path = _resolve_sqlite_path(database_url)
    if not src_path.exists():
        raise BackupError(f"Source SQLite database does not exist: {src_path}")

    tmp_dir = Path(tempfile.mkdtemp(prefix="lp_bk_"))
    try:
        tmp_sqlite = tmp_dir / "snapshot.db"
        src_conn = sqlite3.connect(str(src_path), timeout=10.0)
        dst_conn = sqlite3.connect(str(tmp_sqlite))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        raw_bytes = tmp_sqlite.read_bytes()
        gz_bytes = gzip.compress(raw_bytes, compresslevel=6)
        enc_bytes = fernet.encrypt(gz_bytes)

        enc_path = out_dir / f"{src_path.stem}_{ts}.sqlite.gz.enc"
        enc_path.write_bytes(enc_bytes)
        os.chmod(enc_path, 0o600)
        sha_path = _write_sha256_sidecar(enc_path, enc_bytes)
        return enc_path, sha_path
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def restore_database(
    *,
    encrypted_file: str | Path,
    target: str,
    key: str | None = None,
) -> Path | str:
    """Verifies SHA-256, decrypts Fernet payload, gunzips, and restores SQLite or PostgreSQL."""
    fernet = _resolve_fernet(key)
    enc_path = Path(encrypted_file).resolve()
    if not enc_path.exists():
        raise BackupError(f"Encrypted backup file not found: {enc_path}")

    enc_bytes = enc_path.read_bytes()
    _verify_sha256_sidecar(enc_path, enc_bytes)

    try:
        gz_bytes = fernet.decrypt(enc_bytes)
    except InvalidToken as exc:
        raise BackupError(
            "Decryption failed: invalid encryption key or corrupted ciphertext."
        ) from exc

    try:
        plain_bytes = gzip.decompress(gz_bytes)
    except Exception as exc:
        raise BackupError(f"Decompression failed: {exc}") from exc

    is_pg_archive = ".pgdump." in enc_path.name
    if is_pg_archive and _is_postgres_url(target):
        pg_url = _strip_sqlalchemy_driver(target)
        tmp_dir = Path(tempfile.mkdtemp(prefix="lp_restore_"))
        try:
            dump_file = tmp_dir / "restore.pgdump"
            dump_file.write_bytes(plain_bytes)
            try:
                subprocess.run(
                    [
                        "pg_restore",
                        "--clean",
                        "--if-exists",
                        "--no-owner",
                        "--no-privileges",
                        "--dbname",
                        pg_url,
                        str(dump_file),
                    ],
                    check=True,
                    capture_output=True,
                )
            except FileNotFoundError as exc:
                raise BackupError("pg_restore binary not found on PATH.") from exc
            except subprocess.CalledProcessError as exc:
                err = exc.stderr.decode("utf-8", errors="replace").strip()
                raise BackupError(f"pg_restore failed: {err}") from exc
            return pg_url
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    target_path = Path(target).resolve()
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = target_path.with_suffix(target_path.suffix + ".tmp")
    tmp_out.write_bytes(plain_bytes)
    os.chmod(tmp_out, 0o600)
    tmp_out.replace(target_path)

    if not is_pg_archive:
        conn = sqlite3.connect(str(target_path))
        try:
            row = conn.execute("PRAGMA integrity_check;").fetchone()
            if not row or str(row[0]).lower() != "ok":
                raise BackupError(
                    f"Restored SQLite DB failed PRAGMA integrity_check: {row}"
                )
        finally:
            conn.close()

    return target_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="LedgerPrime MCA Rule 3(5) Encrypted Backup & Restore CLI"
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--backup",
        action="store_true",
        help="Create a timestamped gzip + Fernet encrypted backup.",
    )
    mode.add_argument(
        "--restore",
        metavar="ENCRYPTED_FILE",
        help="Verify SHA-256 checksum, decrypt, and restore an encrypted backup.",
    )
    parser.add_argument(
        "--database-url",
        default=os.getenv("DATABASE_URL", "sqlite+aiosqlite:///./ledgerprime.db"),
        help="Source database URL for --backup (defaults to DATABASE_URL env).",
    )
    parser.add_argument(
        "--output-dir",
        default="./backups",
        help="Destination directory for --backup (default: ./backups).",
    )
    parser.add_argument(
        "--target",
        help="Destination file path or PostgreSQL URL for --restore.",
    )
    parser.add_argument(
        "--key",
        default=None,
        help="Fernet base64 key (defaults to BACKUP_ENCRYPTION_KEY or LEDGERPRIME_FIELD_ENCRYPTION_KEY).",
    )

    args = parser.parse_args(argv)
    try:
        if args.backup:
            enc_path, sha_path = backup_database(
                database_url=args.database_url,
                output_dir=args.output_dir,
                key=args.key,
            )
            print(f"Backup created: {enc_path}")
            print(f"Checksum written: {sha_path}")
            return 0

        if not args.target:
            raise BackupError("--target is required when using --restore.")
        restored = restore_database(
            encrypted_file=args.restore,
            target=args.target,
            key=args.key,
        )
        print(f"Restore verified and completed: {restored}")
        return 0
    except BackupError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # pragma: no cover - defensive CLI guard
        print(f"ERROR: Unexpected failure: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
