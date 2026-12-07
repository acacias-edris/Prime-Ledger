from __future__ import annotations

from collections import deque
import json
import logging
import math
import re
import threading
import time
from typing import Any

from app.core.auth import try_extract_user_id_from_auth_header
from app.core.config import get_settings
from app.models.auth import User
from app.modules.ledger.exceptions import AccountingError

logger = logging.getLogger("ledgerprime.access")

MAX_DEMO_UPLOAD_BYTES = 2 * 1024 * 1024  # 2 MB Neon storage protection for demo user

# Compiled PII & credential scrubbers (GSTIN must run before PAN since GSTIN embeds a PAN)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE)
_COOKIE_HDR_RE = re.compile(
    r"((?:Set-Cookie|Cookie)\s*[:=]\s*)[^\r\n;]+", re.IGNORECASE
)
_GSTIN_RE = re.compile(
    r"\b[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b"
)
_PAN_RE = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
_INDIAN_PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s\-]?)?[6-9]\d{9}(?!\d)")

_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
)


def redact_sensitive_text(text: str) -> str:
    """Masks JWT/Bearer tokens, Cookies, Indian GSTINs, PANs, and phone numbers."""
    if not text:
        return ""
    scrubbed = _BEARER_RE.sub(r"\1[REDACTED]", text)
    scrubbed = _COOKIE_HDR_RE.sub(r"\1[REDACTED]", scrubbed)
    scrubbed = _GSTIN_RE.sub("[REDACTED_GSTIN]", scrubbed)
    scrubbed = _PAN_RE.sub("[REDACTED_PAN]", scrubbed)
    scrubbed = _INDIAN_PHONE_RE.sub("[REDACTED_PHONE]", scrubbed)
    return scrubbed


def enforce_demo_upload_limit(user: User, byte_count: int) -> None:
    """Enforces 2 MB upload ceiling when authenticated as the public portfolio demo user."""
    if user.is_demo_user and byte_count > MAX_DEMO_UPLOAD_BYTES:
        raise AccountingError(
            "Demo sandbox uploads are capped at 2 MB.",
            status_code=413,
            error_code="DEMO_UPLOAD_LIMIT_EXCEEDED",
        )


def max_upload_bytes_for_user(user: User, standard_max_bytes: int) -> int:
    """Returns effective byte ceiling for streaming upload readers."""
    if user.is_demo_user:
        return min(standard_max_bytes, MAX_DEMO_UPLOAD_BYTES)
    return standard_max_bytes


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter (zero Redis dependency)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, str], deque[float]] = {}
        self._checks = 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()
            self._checks = 0

    def _prune_stale_locked(self, now: float, max_window: float = 120.0) -> None:
        stale_keys = [
            k
            for k, dq in self._buckets.items()
            if not dq or (now - dq[-1]) > max_window
        ]
        for k in stale_keys:
            del self._buckets[k]

    def check_and_record(
        self,
        bucket: str,
        client_key: str,
        *,
        limit: int,
        window_seconds: int,
    ) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        composite = (bucket, client_key)

        with self._lock:
            self._checks += 1
            if self._checks % 256 == 0 or len(self._buckets) > 2048:
                self._prune_stale_locked(now)

            dq = self._buckets.setdefault(composite, deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= limit:
                oldest = dq[0]
                retry_after = max(1, int(math.ceil((oldest + window_seconds) - now)))
                return False, retry_after

            dq.append(now)
            return True, 0


rate_limiter = SlidingWindowRateLimiter()


def reset_rate_limiter() -> None:
    """Clears sliding-window buckets (primarily for isolated tests)."""
    rate_limiter.reset()


def _extract_client_ip_from_scope(scope: dict[str, Any]) -> str:
    headers = {
        k.lower(): v.decode("latin-1")
        for k, v in (scope.get("headers") or [])
    }
    xff = headers.get(b"x-forwarded-for", "").strip()
    if xff:
        first = xff.split(",")[0].strip()
        if first:
            return first
    client = scope.get("client")
    if client and isinstance(client, (tuple, list)) and client[0]:
        return str(client[0])
    return "unknown"


def _match_rate_limit_rule(
    method: str, path: str
) -> tuple[str, int, int, bool] | None:
    """
    Returns (bucket_name, limit, window_seconds, include_user_key) or None.
    """
    if method != "POST":
        return None
    if path in ("/api/v1/auth/login", "/api/v1/auth/register"):
        return ("auth_write", 10, 60, False)
    if path == "/api/v1/auth/demo-reset":
        return ("demo_reset", 1, 60, True)
    if (
        path.startswith("/api/v1/imports/")
        or path == "/api/v1/automation/ocr/upload"
        or (path.startswith("/api/v1/banking/accounts/") and path.endswith("/import-csv"))
    ):
        return ("heavy_upload", 20, 60, True)
    return None


class SecurityMiddleware:
    """
    Pure ASGI middleware providing:
      1. Mandatory HTTP security headers on every response.
      2. Sliding-window rate limiting with Retry-After + 429 JSON error.
      3. Structured PII-redacted request access logging.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", "/"))
        query_bytes: bytes = scope.get("query_string") or b""
        query_str = query_bytes.decode("latin-1") if query_bytes else ""
        full_target = f"{path}?{query_str}" if query_str else path

        raw_headers = {
            k.lower(): v.decode("latin-1")
            for k, v in (scope.get("headers") or [])
        }
        auth_header = raw_headers.get(b"authorization")
        user_id_hint = try_extract_user_id_from_auth_header(auth_header)
        client_ip = _extract_client_ip_from_scope(scope)

        settings = get_settings()
        rule = _match_rate_limit_rule(method, path)
        if settings.rate_limit_enabled and rule is not None:
            bucket, limit, window_sec, use_user = rule
            client_key = (
                f"u:{user_id_hint}:{client_ip}"
                if use_user and user_id_hint is not None
                else client_ip
            )
            allowed, retry_after = rate_limiter.check_and_record(
                bucket,
                client_key,
                limit=limit,
                window_seconds=window_sec,
            )
            if not allowed:
                body = json.dumps(
                    {
                        "error_code": "RATE_LIMIT_EXCEEDED",
                        "message": "Too many requests. Please wait before retrying.",
                        "details": {"retry_after": retry_after},
                    }
                ).encode("utf-8")
                headers: list[tuple[bytes, bytes]] = [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"retry-after", str(retry_after).encode("ascii")),
                    *_SECURITY_HEADERS,
                ]
                await send(
                    {
                        "type": "http.response.start",
                        "status": 429,
                        "headers": headers,
                    }
                )
                await send({"type": "http.response.body", "body": body})
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                logger.warning(
                    "%s %s -> 429 (%.1fms) user=%s",
                    method,
                    redact_sensitive_text(full_target),
                    elapsed_ms,
                    user_id_hint or "anon",
                )
                return

        status_code = 500

        async def _send_with_security_headers(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 200))
                existing_headers = list(message.get("headers") or [])
                existing_keys = {k.lower() for k, _ in existing_headers}
                for hk, hv in _SECURITY_HEADERS:
                    if hk not in existing_keys:
                        existing_headers.append((hk, hv))
                message = {**message, "headers": existing_headers}
            await send(message)

        try:
            await self.app(scope, receive, _send_with_security_headers)
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            state = scope.get("state") or {}
            resolved_uid = (
                state.get("user_id")
                if isinstance(state, dict)
                else getattr(state, "user_id", None)
            ) or user_id_hint
            logger.info(
                "%s %s -> %s (%.1fms) user=%s",
                method,
                redact_sensitive_text(full_target),
                status_code,
                elapsed_ms,
                resolved_uid or "anon",
            )
