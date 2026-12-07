from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.core.crypto import get_fernet
from app.core.database import engine
from app.core.security import SecurityMiddleware
from app.modules.audit.router import router as audit_router
from app.modules.auth.router import router as auth_router
from app.modules.automation.router import router as automation_router
from app.modules.banking.router import router as banking_router
from app.modules.core.router import router as core_router
from app.modules.imports.router import router as imports_router
from app.modules.inventory.router import router as inventory_router
from app.modules.invoicing.router import router as invoicing_router
from app.modules.ledger.exceptions import AccountingError
from app.modules.ledger.router import router as ledger_router
from app.modules.reporting.router import router as reporting_router
from app.modules.tax_india.router import router as tax_india_router

settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.validate_production_readiness()
    get_fernet()
    yield
    await engine.dispose()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    lifespan=lifespan,
)

app.add_middleware(SecurityMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition", "Retry-After"],
)


@app.exception_handler(AccountingError)
async def _handle_accounting_error(
    _request: Request, exc: AccountingError
) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        headers=exc.headers or None,
        content={
            "error_code": exc.error_code,
            "message": exc.message,
            "details": exc.details,
        },
    )


@app.exception_handler(OperationalError)
async def _handle_operational_error(
    _request: Request, exc: OperationalError
) -> JSONResponse:
    msg = str(getattr(exc, "orig", exc)).lower()
    if "database is locked" in msg or "database is busy" in msg:
        return JSONResponse(
            status_code=409,
            headers={"Retry-After": "1"},
            content={
                "error_code": "CONCURRENCY_CONFLICT",
                "message": "Database is temporarily locked by another write; please retry.",
                "details": {},
            },
        )
    raise exc


@app.get("/api/v1/health", tags=["system"])
async def health_check() -> dict[str, Any]:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    return {
        "status": "ok",
        "version": settings.app_version,
        "dialect": engine.dialect.name,
        "demo_mode_enabled": settings.demo_mode_enabled,
    }


app.include_router(auth_router)
app.include_router(core_router)
app.include_router(ledger_router)
app.include_router(tax_india_router)
app.include_router(inventory_router)
app.include_router(invoicing_router)
app.include_router(banking_router)
app.include_router(audit_router)
app.include_router(automation_router)
app.include_router(reporting_router)
app.include_router(imports_router)
