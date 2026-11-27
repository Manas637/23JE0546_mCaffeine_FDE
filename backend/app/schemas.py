import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Literal

from pydantic import BaseModel, Field, field_validator


def parse_money_to_paise(value: str | int | float | Decimal | None) -> int | None:
    """Parse INR money strings like '₹1,24,500.00', 'Rs. 124500', 'INR 1,24,500' into integer paise."""
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, Decimal):
        return int((value * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if isinstance(value, float):
        dec = Decimal(str(value))
        return int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

    raw = str(value).strip()
    if not raw:
        return None

    # Remove currency markers (₹, Rs., Rs, INR) and commas/spaces
    cleaned = re.sub(r"(?i)(?:₹|rs\.?|inr)", "", raw)
    cleaned = cleaned.replace(",", "").replace(" ", "").strip()
    if not re.fullmatch(r"-?\d+(?:\.\d{1,4})?", cleaned):
        raise ValueError(f"Invalid monetary amount: {value!r}")

    dec = Decimal(cleaned)
    return int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def paise_to_rupees_str(paise: int | None) -> str | None:
    if paise is None:
        return None
    dec = (Decimal(paise) / Decimal("100")).quantize(Decimal("0.01"))
    return f"{dec:.2f}"


def paise_to_rupees_float(paise: int | None) -> float | None:
    if paise is None:
        return None
    return float((Decimal(paise) / Decimal("100")).quantize(Decimal("0.01")))


def parse_po_date(value: str | date | None) -> date | None:
    """Parse dates like 15-11-2026, 15/11/2026, 15.11.2026, 15 Nov 2026, or ISO YYYY-MM-DD."""
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    raw = str(value).strip()
    if not raw:
        return None

    # Strip ordinal suffixes if any (e.g. 15th Nov 2026)
    raw = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", raw, flags=re.IGNORECASE).strip()

    formats = [
        "%Y-%m-%d",
        "%d-%m-%Y",
        "%d/%m/%Y",
        "%d.%m.%Y",
        "%d %b %Y",
        "%d %B %Y",
        "%d-%b-%Y",
        "%d-%B-%Y",
        "%d %b, %Y",
        "%d %B, %Y",
    ]
    for fmt in formats:
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Unrecognized date format: {value!r}")


def format_date_ddmmyyyy(d: date | None) -> str | None:
    if d is None:
        return None
    return d.strftime("%d-%m-%Y")


# --- Auth Schemas ---

class LoginRequest(BaseModel):
    identifier: str = Field(..., min_length=1, description="Username or email")
    password: str = Field(..., min_length=1)


class UserOut(BaseModel):
    id: str
    username: str
    email: str
    full_name: str
    roles: list[str]


class LoginResponse(BaseModel):
    user: UserOut
    access_token: str
    token_type: str = "bearer"


# --- Line Item Schemas ---

class LineItemIn(BaseModel):
    sku: str = ""
    description: str = ""
    quantity: Decimal | str | int | float
    unit_price: Decimal | str | int | float
    line_total: Decimal | str | int | float | None = None

    @field_validator("quantity", mode="before")
    @classmethod
    def _clean_qty(cls, v):
        if isinstance(v, (int, float, Decimal)):
            return Decimal(str(v))
        cleaned = str(v).replace(",", "").strip()
        try:
            return Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid quantity: {v!r}") from exc


class LineItemOut(BaseModel):
    id: str
    line_order: int
    sku: str
    description: str
    quantity: str
    unit_price_paise: int
    unit_price: str
    line_total_paise: int
    line_total: str
    line_math_ok: bool
    expected_line_total_paise: int


# --- Validation Checks Schemas ---

class CheckIssue(BaseModel):
    field: str
    code: str
    message: str
    severity: Literal["error", "warning"] = "error"


class ValidationSummary(BaseModel):
    can_submit: bool
    required_fields_ok: bool
    numbers_valid: bool
    line_maths_ok: bool
    po_maths_ok: bool
    line_items_checked: bool
    no_duplicate_po_number: bool
    calculated_total_paise: int
    calculated_total: str
    document_total_paise: int | None
    document_total: str | None
    totals_match: bool
    issues: list[CheckIssue] = Field(default_factory=list)


# --- Action History Schemas ---

class ActionHistoryOut(BaseModel):
    id: str
    actor_id: str
    actor_username: str
    action: str
    from_status: str | None
    to_status: str
    remark: str | None
    created_at: datetime


# --- PO Schemas ---

class POCreateOrUpdateRequest(BaseModel):
    po_number: str | None = None
    po_date: str | None = None
    vendor_name: str | None = None
    document_total: str | int | float | Decimal | None = None
    line_items: list[LineItemIn] = Field(default_factory=list)


class RejectRequest(BaseModel):
    reason: str = Field(..., min_length=1)


class POListItemOut(BaseModel):
    id: str
    po_number: str | None
    po_date: str | None  # ISO YYYY-MM-DD
    po_date_display: str | None  # DD-MM-YYYY
    vendor_name: str | None
    document_total_paise: int | None
    document_total: str | None
    calculated_total_paise: int
    calculated_total: str
    totals_match: bool
    extraction_method: str
    status: str
    created_by: str
    creator_username: str
    pdf_filename: str | None
    created_at: datetime
    updated_at: datetime


class PODetailOut(POListItemOut):
    extraction_notes: str | None
    pdf_size_bytes: int | None
    has_pdf: bool
    line_items: list[LineItemOut]
    action_history: list[ActionHistoryOut]
    validation: ValidationSummary
