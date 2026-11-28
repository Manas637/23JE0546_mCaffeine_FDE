import os
import re
from decimal import Decimal
import asyncio

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from starlette.concurrency import run_in_threadpool

from app.auth import get_current_user, has_role
from app.config import get_settings
from app.db import get_db
from app.logging_config import logger
from app.models import POActionHistory, POLineItem, PurchaseOrder, User
from app.pdf_parser import OCRProcessingError, parse_po_pdf
from app.schemas import (
    ActionHistoryOut,
    POCreateOrUpdateRequest,
    PODetailOut,
    POListItemOut,
    RejectRequest,
    format_date_ddmmyyyy,
    paise_to_rupees_str,
    parse_money_to_paise,
    parse_po_date,
)
from app.storage import StorageError, storage_client
from app.validation import compute_line_expected_paise, validate_purchase_order

router = APIRouter(prefix="/api/pos", tags=["purchase-orders"])

EDITABLE_STATUSES = {"DRAFT", "REJECTED"}

# ---------------------------------------------------------------------------
# OCR concurrency limiter
# Initialized lazily on first request so it is created on the running event loop.
# A single asyncio.Semaphore is safe to share across all requests because every
# request runs on the same event loop in a single-process Uvicorn deployment.
# ---------------------------------------------------------------------------
_ocr_semaphore: asyncio.Semaphore | None = None


def _get_ocr_semaphore() -> asyncio.Semaphore:
    global _ocr_semaphore
    if _ocr_semaphore is None:
        _ocr_semaphore = asyncio.Semaphore(get_settings().ocr_max_concurrent)
    return _ocr_semaphore


def _cleanup_uploaded_pdf(object_key: str) -> None:
    """Attempt to delete an orphaned Storage object.

    Called only in pre-commit exception handlers.  Any failure here is logged
    as a warning and suppressed so it never replaces the original exception.
    """
    try:
        storage_client.delete_pdf(object_key)
    except Exception as del_exc:
        logger.warning(
            "Failed to delete orphaned PDF from storage (key=%s): %s",
            object_key,
            del_exc,
        )


def _load_po(db: Session, po_id: str) -> PurchaseOrder:
    po = db.execute(
        select(PurchaseOrder)
        .options(
            selectinload(PurchaseOrder.creator),
            selectinload(PurchaseOrder.line_items),
            selectinload(PurchaseOrder.action_history),
        )
        .where(PurchaseOrder.id == po_id)
    ).scalar_one_or_none()
    if not po:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Purchase order not found.",
        )
    return po


def _assert_can_view_po(user: User, po: PurchaseOrder) -> None:
    is_owner = po.created_by == user.id
    is_approver = has_role(user, "APPROVER")
    if is_owner:
        return
    if is_approver and po.status != "DRAFT":
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="You do not have permission to access this purchase order.",
    )


def _assert_can_edit_po(user: User, po: PurchaseOrder) -> None:
    if po.created_by != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the PO creator can edit this purchase order.",
        )
    if po.status not in EDITABLE_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Purchase order in status '{po.status}' is locked and cannot be edited.",
        )


def _serialize_list_item(po: PurchaseOrder) -> POListItemOut:
    return POListItemOut(
        id=po.id,
        po_number=po.po_number,
        po_date=po.po_date.isoformat() if po.po_date else None,
        po_date_display=format_date_ddmmyyyy(po.po_date),
        vendor_name=po.vendor_name,
        document_total_paise=po.document_total_paise,
        document_total=paise_to_rupees_str(po.document_total_paise),
        calculated_total_paise=po.calculated_total_paise,
        calculated_total=paise_to_rupees_str(po.calculated_total_paise) or "0.00",
        totals_match=po.totals_match,
        extraction_method=po.extraction_method,
        status=po.status,
        created_by=po.created_by,
        creator_username=po.creator.username if po.creator else "",
        pdf_filename=po.pdf_filename,
        created_at=po.created_at,
        updated_at=po.updated_at,
    )


def _extract_persisted_duplicate_po(extraction_notes: str | None) -> str | None:
    if not extraction_notes:
        return None
    m = re.search(r"Duplicate PO detected:\s*'([^']+)'\s*already exists", extraction_notes)
    return m.group(1).strip() if m else None


def _strip_duplicate_note(extraction_notes: str | None) -> str | None:
    if not extraction_notes:
        return None
    parts = [
        part.strip()
        for part in extraction_notes.split("|")
        if part.strip() and not part.strip().startswith("Duplicate PO detected:")
    ]
    return " | ".join(parts) if parts else None


def _safe_pdf_filename(raw_name: str | None) -> str:
    base = os.path.basename((raw_name or "purchase_order.pdf").replace("\\", "/"))
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base).strip("._")
    if not cleaned:
        cleaned = "purchase_order"
    if not cleaned.lower().endswith(".pdf"):
        cleaned += ".pdf"
    return cleaned


def _serialize_detail(
    db: Session,
    po: PurchaseOrder,
    attempted_duplicate_po: str | None = None,
) -> PODetailOut:
    persisted_dup = (
        attempted_duplicate_po
        if attempted_duplicate_po is not None
        else (_extract_persisted_duplicate_po(po.extraction_notes) if po.po_number is None else None)
    )
    summary, line_items_out = validate_purchase_order(
        db, po, override_attempted_po_number=persisted_dup
    )
    history_out = [
        ActionHistoryOut(
            id=h.id,
            actor_id=h.actor_id,
            actor_username=h.actor_username,
            action=h.action,
            from_status=h.from_status,
            to_status=h.to_status,
            remark=h.remark,
            created_at=h.created_at,
        )
        for h in po.action_history
    ]
    return PODetailOut(
        id=po.id,
        po_number=po.po_number,
        po_date=po.po_date.isoformat() if po.po_date else None,
        po_date_display=format_date_ddmmyyyy(po.po_date),
        vendor_name=po.vendor_name,
        document_total_paise=po.document_total_paise,
        document_total=paise_to_rupees_str(po.document_total_paise),
        calculated_total_paise=summary.calculated_total_paise,
        calculated_total=summary.calculated_total,
        totals_match=summary.totals_match,
        extraction_method=po.extraction_method,
        extraction_notes=po.extraction_notes,
        status=po.status,
        created_by=po.created_by,
        creator_username=po.creator.username if po.creator else "",
        pdf_filename=po.pdf_filename,
        pdf_size_bytes=po.pdf_size_bytes,
        has_pdf=bool(po.pdf_storage_key),
        created_at=po.created_at,
        updated_at=po.updated_at,
        line_items=line_items_out,
        action_history=history_out,
        validation=summary,
    )


def _record_history(
    db: Session,
    po_id: str,
    user: User,
    action: str,
    from_status: str | None,
    to_status: str,
    remark: str | None = None,
) -> None:
    db.add(
        POActionHistory(
            po_id=po_id,
            actor_id=user.id,
            actor_username=user.username,
            action=action,
            from_status=from_status,
            to_status=to_status,
            remark=remark,
        )
    )


@router.get("", response_model=list[POListItemOut])
def list_pos(
    scope: str = "all",
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    List POs visible to the current user:
    - Creators see only their own POs.
    - Approvers see SUBMITTED (and decided APPROVED/REJECTED) POs from all creators, never others' DRAFTs.
    - Lead (Creator + Approver) sees both sets according to scope ('mine', 'queue', or 'all').
    """
    is_creator = has_role(current_user, "CREATOR")
    is_approver = has_role(current_user, "APPROVER")

    query = select(PurchaseOrder).options(selectinload(PurchaseOrder.creator))

    if scope == "mine":
        query = query.where(PurchaseOrder.created_by == current_user.id)
    elif scope == "queue":
        if not is_approver:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Approvers can access the approval queue.",
            )
        query = query.where(PurchaseOrder.status == "SUBMITTED")
    else:
        if is_approver and is_creator:
            query = query.where(
                (PurchaseOrder.created_by == current_user.id)
                | (PurchaseOrder.status != "DRAFT")
            )
        elif is_approver:
            query = query.where(PurchaseOrder.status != "DRAFT")
        else:
            query = query.where(PurchaseOrder.created_by == current_user.id)

    rows = db.execute(query.order_by(PurchaseOrder.updated_at.desc())).scalars().all()
    return [_serialize_list_item(po) for po in rows]


@router.post("/upload", response_model=PODetailOut, status_code=status.HTTP_201_CREATED)
async def upload_po_pdf(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not has_role(current_user, "CREATOR"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Creators can upload Purchase Orders.",
        )

    settings = get_settings()
    filename = file.filename or "purchase_order.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only PDF files (.pdf) are supported.",
        )
    if file.content_type and file.content_type not in (
        "application/pdf",
        "application/octet-stream",
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only PDF files are supported.",
        )

    max_bytes = settings.max_pdf_size_bytes
    chunks: list[bytes] = []
    total_size = 0
    while True:
        chunk = await file.read(65536)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="PDF exceeds the maximum allowed size of 5 MB.",
            )
        chunks.append(chunk)

    if total_size == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded PDF is empty.",
        )

    pdf_bytes = b"".join(chunks)
    chunks.clear()
    del chunks
    pdf_size = len(pdf_bytes)
    if not pdf_bytes.startswith(b"%PDF"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File content does not appear to be a valid PDF.",
        )

    # 1. Store original PDF in object storage (never server disk)
    object_key = storage_client.build_object_key(current_user.id, filename)
    try:
        storage_client.upload_pdf(object_key, pdf_bytes)
    except StorageError as exc:
        logger.error("PDF upload storage error for user=%s: %s", current_user.username, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not store PDF in object storage. Please try again.",
        )

    # 2. Extract PO fields & line items (off the async event loop) and persist cleanly
    #
    # IMPORTANT: the try/except below covers ONLY the operations that must be rolled
    # back and whose Storage upload must be cleaned up on failure:
    #   - parsing (possibly OCR)
    #   - database inserts
    #   - db.commit()
    #
    # The post-commit read-back (_load_po / _serialize_detail) is intentionally
    # OUTSIDE this block so that a serialization error never triggers Storage deletion
    # of a PDF that belongs to a successfully committed PO record.
    attempted_dup: str | None = None
    po_id_committed: str | None = None

    try:
        async with _get_ocr_semaphore():
            parsed = await run_in_threadpool(parse_po_pdf, pdf_bytes)
        del pdf_bytes

        calc_total = sum(item.line_total_paise for item in parsed.line_items)
        totals_match = (
            bool(parsed.line_items)
            and parsed.document_total_paise is not None
            and abs(calc_total - parsed.document_total_paise) <= 100
        )

        po_number_clean = parsed.po_number.strip() if parsed.po_number else None
        notes = parsed.notes

        po = PurchaseOrder(
            po_number=po_number_clean,
            po_date=parsed.po_date,
            vendor_name=parsed.vendor_name,
            document_total_paise=parsed.document_total_paise,
            calculated_total_paise=calc_total,
            totals_match=totals_match,
            extraction_method=parsed.extraction_method,
            extraction_notes=notes,
            status="DRAFT",
            created_by=current_user.id,
            pdf_storage_key=object_key,
            pdf_filename=filename,
            pdf_size_bytes=pdf_size,
        )

        # Attempt insert enforcing DB unique constraint on po_number.
        # If duplicate po_number is detected on PDF upload, preserve the DRAFT with po_number=None
        # so the creator sees the highlighted duplicate warning in the review form.
        try:
            with db.begin_nested():
                db.add(po)
                db.flush()
        except IntegrityError:
            attempted_dup = po_number_clean
            po.po_number = None
            dup_note = f"Duplicate PO detected: '{attempted_dup}' already exists in the system."
            po.extraction_notes = f"{notes} | {dup_note}" if notes else dup_note
            db.add(po)
            db.flush()

        for idx, li in enumerate(parsed.line_items):
            db.add(
                POLineItem(
                    po_id=po.id,
                    line_order=idx,
                    sku=li.sku,
                    description=li.description,
                    quantity=li.quantity,
                    unit_price_paise=li.unit_price_paise,
                    line_total_paise=li.line_total_paise,
                )
            )

        _record_history(
            db,
            po_id=po.id,
            user=current_user,
            action="CREATED",
            from_status=None,
            to_status="DRAFT",
            remark=f"Uploaded PDF ({parsed.extraction_method})",
        )
        db.commit()
        po_id_committed = po.id  # commit succeeded — Storage must not be deleted after this

    except OCRProcessingError as exc:
        db.rollback()
        _cleanup_uploaded_pdf(object_key)
        logger.warning("OCR upload rejected for user=%s: %s", current_user.username, exc)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        )
    except HTTPException:
        db.rollback()
        _cleanup_uploaded_pdf(object_key)
        raise
    except Exception:
        db.rollback()
        _cleanup_uploaded_pdf(object_key)
        raise

    # Post-commit: read back the full record and serialize.
    # Any exception here propagates as-is (500).  Storage is never touched because
    # po_id_committed is set only after db.commit() returns successfully.
    loaded = _load_po(db, po_id_committed)
    return _serialize_detail(db, loaded, attempted_duplicate_po=attempted_dup)


@router.post("", response_model=PODetailOut, status_code=status.HTTP_201_CREATED)
def create_manual_po(
    body: POCreateOrUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not has_role(current_user, "CREATOR"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Creators can create Purchase Orders.",
        )

    po = PurchaseOrder(
        extraction_method="manual",
        status="DRAFT",
        created_by=current_user.id,
    )
    _apply_po_fields(po, body)

    try:
        db.add(po)
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="PO number already exists.",
        )

    _replace_line_items(db, po, body)
    _record_history(
        db,
        po_id=po.id,
        user=current_user,
        action="CREATED",
        from_status=None,
        to_status="DRAFT",
        remark="Created manually",
    )
    db.commit()
    return _serialize_detail(db, _load_po(db, po.id))


@router.get("/{po_id}", response_model=PODetailOut)
def get_po(
    po_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    po = _load_po(db, po_id)
    _assert_can_view_po(current_user, po)
    return _serialize_detail(db, po)


def _apply_po_fields(po: PurchaseOrder, body: POCreateOrUpdateRequest) -> None:
    po.po_number = body.po_number.strip() if body.po_number and body.po_number.strip() else None

    try:
        po.po_date = parse_po_date(body.po_date) if body.po_date else None
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    po.vendor_name = body.vendor_name.strip() if body.vendor_name and body.vendor_name.strip() else None

    try:
        po.document_total_paise = (
            parse_money_to_paise(body.document_total)
            if body.document_total is not None and str(body.document_total).strip() != ""
            else None
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


def _replace_line_items(db: Session, po: PurchaseOrder, body: POCreateOrUpdateRequest) -> None:
    for existing in list(po.line_items):
        db.delete(existing)
    db.flush()

    calc_total = 0
    for idx, item in enumerate(body.line_items):
        try:
            unit_p = parse_money_to_paise(item.unit_price)
            if unit_p is None:
                raise ValueError("Unit price is required")
            if item.line_total is not None and str(item.line_total).strip() != "":
                line_t = parse_money_to_paise(item.line_total) or 0
            else:
                line_t = compute_line_expected_paise(Decimal(item.quantity), unit_p)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

        calc_total += line_t
        db.add(
            POLineItem(
                po_id=po.id,
                line_order=idx,
                sku=item.sku.strip(),
                description=item.description.strip(),
                quantity=Decimal(item.quantity),
                unit_price_paise=unit_p,
                line_total_paise=line_t,
            )
        )

    po.calculated_total_paise = calc_total
    po.totals_match = (
        len(body.line_items) > 0
        and po.document_total_paise is not None
        and abs(calc_total - po.document_total_paise) <= 100
    )


@router.put("/{po_id}", response_model=PODetailOut)
def update_po(
    po_id: str,
    body: POCreateOrUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    po = _load_po(db, po_id)
    _assert_can_edit_po(current_user, po)

    try:
        _apply_po_fields(po, body)
        _replace_line_items(db, po, body)
        if po.po_number:
            po.extraction_notes = _strip_duplicate_note(po.extraction_notes)
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="PO number already exists.",
        )

    _record_history(
        db,
        po_id=po.id,
        user=current_user,
        action="EDITED",
        from_status=po.status,
        to_status=po.status,
        remark="Updated PO fields/line items",
    )
    db.commit()
    return _serialize_detail(db, _load_po(db, po.id))


@router.post("/{po_id}/submit", response_model=PODetailOut)
def submit_po(
    po_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    po = _load_po(db, po_id)
    if po.created_by != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the PO creator can submit this purchase order.",
        )
    if po.status not in EDITABLE_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot submit a purchase order in status '{po.status}'.",
        )

    summary, _ = validate_purchase_order(db, po)
    if not summary.no_duplicate_po_number:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="PO number already exists.",
        )
    if not summary.can_submit:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "message": "PO failed server validation checks and cannot be submitted.",
                "issues": [issue.model_dump() for issue in summary.issues],
            },
        )

    prev_status = po.status
    action_name = "RESUBMITTED" if prev_status == "REJECTED" else "SUBMITTED"

    # Atomic conditional update
    result = db.execute(
        update(PurchaseOrder)
        .where(PurchaseOrder.id == po.id, PurchaseOrder.status.in_(list(EDITABLE_STATUSES)))
        .values(status="SUBMITTED", calculated_total_paise=summary.calculated_total_paise, totals_match=summary.totals_match)
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Purchase order status changed concurrently.",
        )

    _record_history(
        db,
        po_id=po.id,
        user=current_user,
        action=action_name,
        from_status=prev_status,
        to_status="SUBMITTED",
        remark="Resubmitted after rejection" if prev_status == "REJECTED" else "Submitted for Finance approval",
    )
    db.commit()
    logger.info("PO %s %s by %s", po.po_number or po.id, action_name, current_user.username)
    return _serialize_detail(db, _load_po(db, po.id))


@router.post("/{po_id}/approve", response_model=PODetailOut)
def approve_po(
    po_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not has_role(current_user, "APPROVER"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Approvers can approve purchase orders.",
        )

    po = _load_po(db, po_id)
    if po.created_by == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Nobody can approve their own purchase order.",
        )

    # Atomic conditional update guarantees two simultaneous approve clicks cannot both succeed
    result = db.execute(
        update(PurchaseOrder)
        .where(PurchaseOrder.id == po.id, PurchaseOrder.status == "SUBMITTED")
        .values(status="APPROVED")
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only a SUBMITTED PO can be approved (current status: '{po.status}').",
        )

    _record_history(
        db,
        po_id=po.id,
        user=current_user,
        action="APPROVED",
        from_status="SUBMITTED",
        to_status="APPROVED",
        remark="Approved by Finance",
    )
    db.commit()
    logger.info("PO %s APPROVED by %s", po.po_number or po.id, current_user.username)
    return _serialize_detail(db, _load_po(db, po.id))


@router.post("/{po_id}/reject", response_model=PODetailOut)
def reject_po(
    po_id: str,
    body: RejectRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not has_role(current_user, "APPROVER"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Approvers can reject purchase orders.",
        )

    reason = body.reason.strip()
    if not reason:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A non-empty rejection reason is required.",
        )

    po = _load_po(db, po_id)
    if po.created_by == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Nobody can reject their own purchase order.",
        )

    result = db.execute(
        update(PurchaseOrder)
        .where(PurchaseOrder.id == po.id, PurchaseOrder.status == "SUBMITTED")
        .values(status="REJECTED")
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only a SUBMITTED PO can be rejected (current status: '{po.status}').",
        )

    _record_history(
        db,
        po_id=po.id,
        user=current_user,
        action="REJECTED",
        from_status="SUBMITTED",
        to_status="REJECTED",
        remark=reason,
    )
    db.commit()
    logger.info("PO %s REJECTED by %s", po.po_number or po.id, current_user.username)
    return _serialize_detail(db, _load_po(db, po.id))


@router.get("/{po_id}/pdf")
def get_po_pdf(
    po_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    po = _load_po(db, po_id)
    _assert_can_view_po(current_user, po)
    if not po.pdf_storage_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No original PDF is attached to this purchase order.",
        )

    signed_url = storage_client.create_signed_url(po.pdf_storage_key, expires_in=300)
    if signed_url:
        return RedirectResponse(url=signed_url, status_code=status.HTTP_302_FOUND)

    try:
        pdf_bytes = storage_client.download_pdf(po.pdf_storage_key)
    except StorageError as exc:
        logger.error("Failed to fetch PDF for po=%s: %s", po.id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not load original PDF from storage.",
        )

    filename = _safe_pdf_filename(po.pdf_filename)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@router.delete("/{po_id}")
def discard_draft_po(
    po_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Allow a creator to discard their own DRAFT PO (never SUBMITTED/APPROVED/REJECTED)."""
    po = _load_po(db, po_id)
    if po.created_by != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the PO creator can discard this draft.",
        )
    if po.status != "DRAFT":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only DRAFT purchase orders can be discarded (current status: '{po.status}').",
        )

    storage_key = po.pdf_storage_key
    db.delete(po)
    db.commit()

    if storage_key:
        storage_client.delete_pdf(storage_key)

    logger.info("Draft PO %s discarded by %s", po_id, current_user.username)
    return {"message": "Draft discarded."}
