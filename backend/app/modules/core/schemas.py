from __future__ import annotations

from datetime import date
from pydantic import BaseModel, Field, model_validator

from app.core.money import MoneyStr
from app.modules.ledger.schemas import FiscalYearRead
from app.modules.tax_india.validators import VALID_STATE_CODES, validate_gstin


class CompanyCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    legal_name: str = Field(min_length=2, max_length=160)
    gstin: str | None = Field(default=None, max_length=32)
    state_code: str = Field(min_length=2, max_length=2)
    fy_start_year: int = Field(ge=2000, le=2099)
    address: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _validate_indian_company(self) -> "CompanyCreateRequest":
        sc = self.state_code.strip()
        if sc not in (VALID_STATE_CODES - {"96"}):
            raise ValueError(f"Invalid Indian GST state_code '{sc}'.")
        self.state_code = sc
        if self.gstin is not None and self.gstin.strip():
            norm_g = self.gstin.strip().upper()
            if not validate_gstin(norm_g):
                raise ValueError(
                    f"GSTIN '{norm_g}' failed Indian 15-char format or Mod-36 check digit validation."
                )
            if norm_g[:2] != sc:
                raise ValueError(
                    f"GSTIN state prefix '{norm_g[:2]}' does not match state_code '{sc}'."
                )
            self.gstin = norm_g
        else:
            self.gstin = None
        return self


class CompanyListItemRead(BaseModel):
    id: int
    name: str
    legal_name: str
    gstin: str | None
    state_code: str
    address: str | None = None
    base_currency: str
    number_format: str
    active_fiscal_year: FiscalYearRead


class FiscalYearCreateRequest(BaseModel):
    fy_start_year: int = Field(ge=2000, le=2099)


class FiscalYearLockRequest(BaseModel):
    lock_date: date | None = None
    is_closed: bool | None = None
    reason: str | None = Field(default=None, max_length=255)


class FiscalYearCarryForwardRequest(BaseModel):
    target_fiscal_year_id: int | None = Field(default=None, ge=1)


class FiscalYearCarryForwardResponse(BaseModel):
    source_fy_id: int
    target_fy_id: int
    opening_voucher_id: int
    opening_voucher_number: str
    net_profit_transferred: MoneyStr
    total_opening_dr: MoneyStr
    total_opening_cr: MoneyStr
    difference: MoneyStr
