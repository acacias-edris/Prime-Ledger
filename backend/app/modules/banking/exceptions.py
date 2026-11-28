from __future__ import annotations

from app.modules.ledger.exceptions import AccountingError


class PayloadTooLargeError(AccountingError):
    status_code = 413
    error_code = "PAYLOAD_TOO_LARGE"


class CsvParseError(AccountingError):
    status_code = 400
    error_code = "CSV_PARSE_ERROR"


class PolarityMismatchError(AccountingError):
    status_code = 422
    error_code = "POLARITY_MISMATCH"


class BankingOverAllocationError(AccountingError):
    status_code = 422
    error_code = "OVER_ALLOCATION"


class InvalidReconciliationError(AccountingError):
    status_code = 422
    error_code = "INVALID_RECONCILIATION"
