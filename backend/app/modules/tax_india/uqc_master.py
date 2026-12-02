from __future__ import annotations

from dataclasses import dataclass

from app.modules.ledger.exceptions import AccountingError


@dataclass(frozen=True, slots=True)
class GstUqcEntry:
    code: str
    label: str
    category: str
    default_decimals: int


GST_UQC_CATALOG: tuple[GstUqcEntry, ...] = (
    # Count / Packaging (24)
    GstUqcEntry("NOS", "Numbers", "Count / Packaging", 0),
    GstUqcEntry("PCS", "Pieces", "Count / Packaging", 0),
    GstUqcEntry("PAC", "Packs", "Count / Packaging", 0),
    GstUqcEntry("BOX", "Box", "Count / Packaging", 0),
    GstUqcEntry("CTN", "Cartons", "Count / Packaging", 0),
    GstUqcEntry("BAG", "Bags", "Count / Packaging", 0),
    GstUqcEntry("BAL", "Bale", "Count / Packaging", 0),
    GstUqcEntry("BDL", "Bundles", "Count / Packaging", 0),
    GstUqcEntry("BKL", "Buckles", "Count / Packaging", 0),
    GstUqcEntry("BTL", "Bottles", "Count / Packaging", 0),
    GstUqcEntry("BUN", "Bunches", "Count / Packaging", 0),
    GstUqcEntry("CAN", "Cans", "Count / Packaging", 0),
    GstUqcEntry("DRM", "Drums", "Count / Packaging", 0),
    GstUqcEntry("DOZ", "Dozens", "Count / Packaging", 0),
    GstUqcEntry("GRS", "Gross", "Count / Packaging", 0),
    GstUqcEntry("GGK", "Great Gross", "Count / Packaging", 0),
    GstUqcEntry("PRS", "Pairs", "Count / Packaging", 0),
    GstUqcEntry("ROL", "Rolls", "Count / Packaging", 0),
    GstUqcEntry("SET", "Sets", "Count / Packaging", 0),
    GstUqcEntry("TBS", "Tablets", "Count / Packaging", 0),
    GstUqcEntry("THD", "Thousands", "Count / Packaging", 0),
    GstUqcEntry("TUB", "Tubes", "Count / Packaging", 0),
    GstUqcEntry("UNT", "Units", "Count / Packaging", 0),
    GstUqcEntry("BOU", "Billions of Units", "Count / Packaging", 0),
    # Weight (7)
    GstUqcEntry("KGS", "Kilograms", "Weight", 3),
    GstUqcEntry("GMS", "Grams", "Weight", 2),
    GstUqcEntry("TGM", "Ten Grams", "Weight", 2),
    GstUqcEntry("QTL", "Quintal", "Weight", 3),
    GstUqcEntry("TON", "Tonnes", "Weight", 3),
    GstUqcEntry("MTS", "Metric Ton", "Weight", 3),
    GstUqcEntry("CRT", "Carat", "Weight", 2),
    # Length / Area (8)
    GstUqcEntry("MTR", "Meters", "Length / Area", 2),
    GstUqcEntry("CMS", "Centimeters", "Length / Area", 2),
    GstUqcEntry("KME", "Kilometre", "Length / Area", 3),
    GstUqcEntry("YDS", "Yards", "Length / Area", 2),
    GstUqcEntry("GYD", "Gross Yards", "Length / Area", 2),
    GstUqcEntry("SQF", "Square Feet", "Length / Area", 2),
    GstUqcEntry("SQM", "Square Meters", "Length / Area", 2),
    GstUqcEntry("SQY", "Square Yards", "Length / Area", 2),
    # Volume (6)
    GstUqcEntry("LTR", "Litres", "Volume", 3),
    GstUqcEntry("MLT", "Millilitre", "Volume", 2),
    GstUqcEntry("KLR", "Kilolitre", "Volume", 3),
    GstUqcEntry("CBM", "Cubic Meters", "Volume", 3),
    GstUqcEntry("CCM", "Cubic Centimeters", "Volume", 2),
    GstUqcEntry("UGS", "US Gallons", "Volume", 3),
    # Other / Services (2)
    GstUqcEntry("OTH", "Others", "Other / Services", 2),
    GstUqcEntry("NA", "Not Applicable - Services/SAC", "Other / Services", 0),
)

GST_UQC_BY_CODE: dict[str, GstUqcEntry] = {e.code: e for e in GST_UQC_CATALOG}
VALID_GST_UQC_CODES: frozenset[str] = frozenset(GST_UQC_BY_CODE.keys())


def validate_uqc_code(code: str, is_service: bool = False) -> str:
    """
    Normalizes and validates a GSTN/NIC UQC code against the 47-code official master.
    Enforces 'NA' when is_service=True.
    """
    normalized = (code or "").strip().upper()
    if not normalized or normalized not in VALID_GST_UQC_CODES:
        raise AccountingError(
            f"Invalid GST UQC code '{code}'. Must be one of the 47 official GSTN UQC codes.",
            status_code=422,
            error_code="INVALID_UQC_CODE",
        )
    if is_service and normalized != "NA":
        raise AccountingError(
            f"Services / SAC codes must use UQC 'NA', got '{normalized}'.",
            status_code=422,
            error_code="INVALID_UQC_FOR_SERVICE",
        )
    return normalized
