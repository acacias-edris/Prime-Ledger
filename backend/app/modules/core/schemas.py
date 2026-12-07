from __future__ import annotations

import base64
from datetime import date
import re
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.core.money import MoneyStr
from app.modules.ledger.schemas import FiscalYearRead
from app.modules.tax_india.validators import VALID_STATE_CODES, validate_gstin

_IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
_UPI_VPA_RE = re.compile(r"^[a-zA-Z0-9._-]{2,256}@[a-zA-Z]{2,64}$")
_LOGO_DATA_URL_RE = re.compile(
    r"^data:image/(png|jpeg|jpg|webp);base64,([A-Za-z0-9+/=\s]+)$"
)
MAX_LOGO_BYTES = 153600  # 150 KB strict client/server limit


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


class InvoiceTemplateConfig(BaseModel):
    layout: Literal["CLASSIC_GST", "CLEAN_MODERN", "COMPACT_SERVICE"] = "CLASSIC_GST"
    header_style: Literal["MONOCHROME", "SUBTLE_SLATE", "CLASSIC_BORDERED"] = "MONOCHROME"
    bank_name: str | None = Field(default=None, max_length=120)
    bank_ifsc: str | None = Field(default=None, max_length=16)
    bank_account_masked: str | None = Field(default=None, max_length=32)
    bank_branch: str | None = Field(default=None, max_length=120)
    upi_vpa: str | None = Field(default=None, max_length=320)
    upi_payee_name: str | None = Field(default=None, max_length=120)
    logo_data_url: str | None = None
    signatory_title: str = Field(default="Authorised Signatory", max_length=80)
    terms_and_conditions: str | None = Field(default=None, max_length=1000)
    show_hsn: bool = True
    show_uqc: bool = True
    show_discount: bool = True
    show_upi_qr: bool = True
    show_bank_details: bool = True
    show_batch_expiry: bool = True

    @model_validator(mode="after")
    def _validate_template(self) -> "InvoiceTemplateConfig":
        if self.bank_ifsc is not None:
            cleaned_ifsc = self.bank_ifsc.strip().upper()
            if cleaned_ifsc:
                if not _IFSC_RE.match(cleaned_ifsc):
                    raise ValueError(
                        "Invalid IFSC format. Expected 11 characters like HDFC0000482."
                    )
                self.bank_ifsc = cleaned_ifsc
            else:
                self.bank_ifsc = None

        if self.upi_vpa is not None:
            cleaned_vpa = self.upi_vpa.strip()
            if cleaned_vpa:
                if not _UPI_VPA_RE.match(cleaned_vpa):
                    raise ValueError(
                        "Invalid UPI VPA format. Expected handle@bank (e.g., bharathardware@upi)."
                    )
                self.upi_vpa = cleaned_vpa
            else:
                self.upi_vpa = None

        if self.logo_data_url is not None:
            raw_logo = self.logo_data_url.strip()
            if not raw_logo:
                self.logo_data_url = None
            else:
                if len(raw_logo) > MAX_LOGO_BYTES:
                    raise ValueError(
                        "Logo data URL exceeds maximum 150 KB size limit."
                    )
                m = _LOGO_DATA_URL_RE.match(raw_logo)
                if m is None:
                    raise ValueError(
                        "Logo must be a valid base64 data:image/(png|jpeg|jpg|webp) URI; SVG and HTML URIs are forbidden."
                    )
                b64_part = re.sub(r"\s+", "", m.group(2))
                try:
                    decoded = base64.b64decode(b64_part, validate=True)
                except Exception as exc:
                    raise ValueError(f"Logo base64 payload is malformed: {exc}") from exc
                if len(decoded) > MAX_LOGO_BYTES:
                    raise ValueError(
                        "Decoded logo image exceeds maximum 150 KB size limit."
                    )
                self.logo_data_url = raw_logo

        if not self.signatory_title.strip():
            self.signatory_title = "Authorised Signatory"
        else:
            self.signatory_title = self.signatory_title.strip()
        return self


class InvoiceTemplateRead(InvoiceTemplateConfig):
    company_id: int
    company_legal_name: str
