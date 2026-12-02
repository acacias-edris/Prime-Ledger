from __future__ import annotations

from datetime import date

from app.core.config import get_settings
from app.modules.automation.schemas import GspGstinLookupResponse
from app.modules.ledger.exceptions import AccountingError
from app.modules.tax_india.validators import validate_gstin

_GST_STATE_NAMES: dict[str, str] = {
    "01": "Jammu & Kashmir",
    "02": "Himachal Pradesh",
    "03": "Punjab",
    "04": "Chandigarh",
    "05": "Uttarakhand",
    "06": "Haryana",
    "07": "Delhi",
    "08": "Rajasthan",
    "09": "Uttar Pradesh",
    "10": "Bihar",
    "11": "Sikkim",
    "12": "Arunachal Pradesh",
    "13": "Nagaland",
    "14": "Manipur",
    "15": "Mizoram",
    "16": "Tripura",
    "17": "Meghalaya",
    "18": "Assam",
    "19": "West Bengal",
    "20": "Jharkhand",
    "21": "Odisha",
    "22": "Chhattisgarh",
    "23": "Madhya Pradesh",
    "24": "Gujarat",
    "26": "Dadra & Nagar Haveli and Daman & Diu",
    "27": "Maharashtra",
    "29": "Karnataka",
    "30": "Goa",
    "31": "Lakshadweep",
    "32": "Kerala",
    "33": "Tamil Nadu",
    "34": "Puducherry",
    "35": "Andaman & Nicobar Islands",
    "36": "Telangana",
    "37": "Andhra Pradesh",
    "38": "Ladakh",
    "97": "Other Territory",
}


class IndiaGspFilingAdapter:
    """India GST Suvidha Provider (GSP) sandbox/live adapter."""

    def mode(self) -> str:
        settings = get_settings()
        return "LIVE_CONFIGURED" if settings.gsp_api_key else "SANDBOX"

    async def request_otp(self, gstin: str) -> dict[str, str]:
        norm = (gstin or "").strip().upper()
        if not validate_gstin(norm):
            raise AccountingError(
                f"Invalid Indian GSTIN '{gstin}'.",
                status_code=422,
                error_code="INVALID_GSTIN",
            )
        return {
            "gstin": norm,
            "status": "SANDBOX_OTP_SENT",
            "mode": self.mode(),
        }

    async def lookup_gstin_status(self, gstin: str) -> GspGstinLookupResponse:
        norm = (gstin or "").strip().upper()
        if not validate_gstin(norm):
            raise AccountingError(
                f"GSTIN '{gstin}' failed Indian 15-char Mod-36 checksum validation.",
                status_code=422,
                error_code="INVALID_GSTIN",
            )
        state_code = norm[:2]
        state_name = _GST_STATE_NAMES.get(state_code, f"State {state_code}")
        pan = norm[2:12]
        return GspGstinLookupResponse(
            gstin=norm,
            legal_name=f"Synthetic Registered Taxpayer ({pan})",
            trade_name=f"{state_name} Enterprise · {pan[:5]}",
            state_code=state_code,
            status="ACTIVE",
            taxpayer_type="Regular GSTP",
            registration_date=date(2017, 7, 1),
            mode=self.mode(),
        )

    async def push_gstr1_sandbox(self, period: str, payload: dict) -> dict[str, str | int]:
        return {
            "return_period": period,
            "status": "SANDBOX_ACKNOWLEDGED",
            "reference_id": f"GSP-GSTR1-{period}",
            "mode": self.mode(),
            "b2b_count": len(payload.get("b2b") or []),
        }

    async def pull_gstr2b_sandbox(self, period: str) -> dict[str, str]:
        return {
            "return_period": period,
            "status": "SANDBOX_READY",
            "mode": self.mode(),
        }
