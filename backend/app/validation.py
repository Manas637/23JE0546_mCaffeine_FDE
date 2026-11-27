from decimal import Decimal, ROUND_HALF_UP
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import POLineItem, PurchaseOrder
from app.schemas import (
    CheckIssue,
    LineItemOut,
    ValidationSummary,
    paise_to_rupees_str,
)

TOLERANCE_PAISE = 100  # ₹1 tolerance = 100 paise


def format_quantity(qty: Decimal) -> str:
    """Format a Decimal quantity in normal fixed-point notation (never scientific notation)."""
    fixed = f"{qty:f}"
    if "." in fixed:
        fixed = fixed.rstrip("0").rstrip(".")
    return "0" if fixed in {"", "-0"} else fixed


def compute_line_expected_paise(quantity: Decimal, unit_price_paise: int) -> int:
    expected = (quantity * Decimal(unit_price_paise)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
    return int(expected)


def validate_purchase_order(
    db: Session,
    po: PurchaseOrder,
    override_attempted_po_number: str | None = None,
) -> tuple[ValidationSummary, list[LineItemOut]]:
    """Run all 5 server-side checks on a PurchaseOrder and return summary + line details."""
    issues: list[CheckIssue] = []

    po_num = (override_attempted_po_number or po.po_number or "").strip()

    # Check 1: Required fields (PO number, date, vendor, PO total)
    required_fields_ok = True
    if not po_num:
        required_fields_ok = False
        issues.append(
            CheckIssue(
                field="po_number",
                code="REQUIRED_PO_NUMBER",
                message="PO Number is required.",
            )
        )
    if po.po_date is None:
        required_fields_ok = False
        issues.append(
            CheckIssue(
                field="po_date",
                code="REQUIRED_PO_DATE",
                message="PO Date is required (DD-MM-YYYY or YYYY-MM-DD).",
            )
        )
    if not (po.vendor_name or "").strip():
        required_fields_ok = False
        issues.append(
            CheckIssue(
                field="vendor_name",
                code="REQUIRED_VENDOR",
                message="Vendor name is required.",
            )
        )
    if po.document_total_paise is None:
        required_fields_ok = False
        issues.append(
            CheckIssue(
                field="document_total",
                code="REQUIRED_TOTAL",
                message="PO Total amount is required.",
            )
        )
    elif po.document_total_paise <= 0:
        required_fields_ok = False
        issues.append(
            CheckIssue(
                field="document_total",
                code="INVALID_TOTAL",
                message="PO Total amount must be positive.",
            )
        )

    # Check 2 & 3: Valid numbers & Line maths (qty * unit_price = line_total within ₹1)
    numbers_valid = True
    line_maths_ok = True
    calculated_total_paise = 0
    line_items_out: list[LineItemOut] = []

    items: list[POLineItem] = list(po.line_items or [])
    for idx, item in enumerate(items):
        qty = Decimal(item.quantity or 0)
        unit_p = int(item.unit_price_paise or 0)
        line_t = int(item.line_total_paise or 0)
        expected_line_p = compute_line_expected_paise(qty, unit_p)

        item_numbers_ok = qty > Decimal("0") and unit_p > 0 and line_t >= 0
        if not item_numbers_ok:
            numbers_valid = False
            issues.append(
                CheckIssue(
                    field=f"line_items[{idx}]",
                    code="INVALID_LINE_NUMBER",
                    message=f"Row {idx + 1} ({item.sku or item.description or 'item'}): quantity and unit price must be positive.",
                )
            )

        diff = abs(expected_line_p - line_t)
        line_ok = item_numbers_ok and (diff <= TOLERANCE_PAISE)
        if item_numbers_ok and diff > TOLERANCE_PAISE:
            line_maths_ok = False
            issues.append(
                CheckIssue(
                    field=f"line_items[{idx}].line_total",
                    code="LINE_MATH_MISMATCH",
                    message=(
                        f"Row {idx + 1} ({item.sku or 'line'}): qty × unit price = "
                        f"₹{paise_to_rupees_str(expected_line_p)}, but line total is "
                        f"₹{paise_to_rupees_str(line_t)}."
                    ),
                )
            )

        calculated_total_paise += line_t
        line_items_out.append(
            LineItemOut(
                id=item.id,
                line_order=item.line_order,
                sku=item.sku,
                description=item.description,
                quantity=format_quantity(qty),
                unit_price_paise=unit_p,
                unit_price=paise_to_rupees_str(unit_p) or "0.00",
                line_total_paise=line_t,
                line_total=paise_to_rupees_str(line_t) or "0.00",
                line_math_ok=line_ok,
                expected_line_total_paise=expected_line_p,
            )
        )

    # Check 4: PO maths (sum of line totals = PO total within ₹1)
    # If no line items, show "Line items not checked" instead of passing silently.
    line_items_checked = len(items) > 0
    if not line_items_checked:
        po_maths_ok = False
        totals_match = False
        issues.append(
            CheckIssue(
                field="line_items",
                code="LINE_ITEMS_NOT_CHECKED",
                message="Line items not checked: add at least one line item so the PO total can be verified.",
                severity="warning",
            )
        )
    else:
        if po.document_total_paise is not None:
            totals_diff = abs(calculated_total_paise - po.document_total_paise)
            totals_match = totals_diff <= TOLERANCE_PAISE
            po_maths_ok = totals_match
            if not totals_match:
                issues.append(
                    CheckIssue(
                        field="document_total",
                        code="PO_TOTAL_MISMATCH",
                        message=(
                            f"PO total mismatch: line items sum to ₹{paise_to_rupees_str(calculated_total_paise)}, "
                            f"but document PO total is ₹{paise_to_rupees_str(po.document_total_paise)}."
                        ),
                    )
                )
        else:
            totals_match = False
            po_maths_ok = False

    # Check 5: No duplicates (across any status, any creator)
    # Never expose whose PO it is or its contents.
    no_duplicate_po_number = True
    if po_num:
        dup_query = select(PurchaseOrder.id).where(
            func.lower(func.trim(PurchaseOrder.po_number)) == po_num.lower(),
            PurchaseOrder.id != po.id,
        )
        existing_id = db.execute(dup_query).scalar_one_or_none()
        if existing_id is not None or override_attempted_po_number is not None:
            no_duplicate_po_number = False
            issues.append(
                CheckIssue(
                    field="po_number",
                    code="DUPLICATE_PO_NUMBER",
                    message=f"PO number '{po_num}' already exists in the system.",
                )
            )

    can_submit = (
        required_fields_ok
        and numbers_valid
        and line_maths_ok
        and line_items_checked
        and po_maths_ok
        and no_duplicate_po_number
    )

    summary = ValidationSummary(
        can_submit=can_submit,
        required_fields_ok=required_fields_ok,
        numbers_valid=numbers_valid,
        line_maths_ok=line_maths_ok,
        po_maths_ok=po_maths_ok,
        line_items_checked=line_items_checked,
        no_duplicate_po_number=no_duplicate_po_number,
        calculated_total_paise=calculated_total_paise,
        calculated_total=paise_to_rupees_str(calculated_total_paise) or "0.00",
        document_total_paise=po.document_total_paise,
        document_total=paise_to_rupees_str(po.document_total_paise),
        totals_match=totals_match,
        issues=issues,
    )
    return summary, line_items_out
