import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

import fitz  # PyMuPDF
import pytesseract
from PIL import Image
from pytesseract import Output

from app.config import get_settings
from app.logging_config import logger
from app.schemas import parse_money_to_paise, parse_po_date

# Cap Tesseract/OpenMP thread usage once at module load so it is effective for every
# subprocess that Tesseract spawns, regardless of which request triggers OCR first.
os.environ.setdefault("OMP_THREAD_LIMIT", "1")


class OCRProcessingError(Exception):
    """Raised when OCR cannot process an unreadable PDF safely."""


@dataclass
class WordBox:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    page: int = 0

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2.0


@dataclass
class ParsedLineItem:
    sku: str
    description: str
    quantity: Decimal
    unit_price_paise: int
    line_total_paise: int


@dataclass
class ParsedPOResult:
    po_number: str | None = None
    po_date: date | None = None
    vendor_name: str | None = None
    document_total_paise: int | None = None
    line_items: list[ParsedLineItem] = field(default_factory=list)
    extraction_method: str = "text_layer"  # text_layer | ocr | manual
    readable: bool = True
    notes: str | None = None


PO_KEYWORDS = {
    "purchase",
    "order",
    "po",
    "vendor",
    "supplier",
    "qty",
    "quantity",
    "total",
    "amount",
    "date",
    "sku",
    "description",
    "rate",
    "price",
    "item",
}


def is_text_readable(text: str) -> tuple[bool, str]:
    """Check whether extracted PDF text makes sense (not empty scan, not garbled font encoding)."""
    stripped = re.sub(r"\s+", "", text)
    if len(stripped) < 25:
        return False, "No usable text layer found (likely a scanned PDF)."

    # Allowed characters: standard ASCII printable + Indian Rupee symbol
    allowed = sum(1 for ch in stripped if (32 <= ord(ch) <= 126) or ch == "₹")
    allowed_ratio = allowed / len(stripped)

    ascii_alnum = sum(1 for ch in stripped if ch.isascii() and ch.isalnum())
    alnum_ratio = ascii_alnum / len(stripped)

    words = re.findall(r"[A-Za-z]{2,}", text.lower())
    keyword_hits = len(set(words) & PO_KEYWORDS)

    if allowed_ratio < 0.85 or alnum_ratio < 0.45 or keyword_hits < 2:
        return (
            False,
            f"Text layer appears garbled (allowed={allowed_ratio:.2f}, alnum={alnum_ratio:.2f}, keywords={keyword_hits}).",
        )
    return True, "Readable digital text layer."


def _group_words_into_lines(words: list[WordBox], y_tolerance: float = 5.0) -> list[list[WordBox]]:
    if not words:
        return []
    sorted_words = sorted(words, key=lambda w: (w.page, round(w.y0 / y_tolerance), w.y0, w.x0))
    lines: list[list[WordBox]] = []
    current_line: list[WordBox] = []
    current_y: float | None = None
    current_page: int | None = None

    for w in sorted_words:
        if (
            current_line
            and w.page == current_page
            and current_y is not None
            and abs(w.yc - current_y) <= y_tolerance
        ):
            current_line.append(w)
            current_y = sum(item.yc for item in current_line) / len(current_line)
        else:
            if current_line:
                lines.append(sorted(current_line, key=lambda item: item.x0))
            current_line = [w]
            current_y = w.yc
            current_page = w.page

    if current_line:
        lines.append(sorted(current_line, key=lambda item: item.x0))
    return lines


def _line_text(line: list[WordBox]) -> str:
    return " ".join(w.text for w in line).strip()


def _extract_words_from_text_layer(doc: fitz.Document) -> tuple[list[WordBox], float]:
    words: list[WordBox] = []
    page_width = 595.0
    for page_idx, page in enumerate(doc):
        if page_idx == 0:
            page_width = float(page.rect.width or 595.0)
        for raw in page.get_text("words"):
            x0, y0, x1, y1, text = raw[0], raw[1], raw[2], raw[3], str(raw[4]).strip()
            if text:
                words.append(WordBox(x0=x0, y0=y0, x1=x1, y1=y1, text=text, page=page_idx))
    return words, page_width


def _configure_tesseract() -> str | None:
    settings = get_settings()
    if settings.tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd
        return settings.tesseract_cmd
    found = shutil.which("tesseract")
    if found:
        pytesseract.pytesseract.tesseract_cmd = found
        return found
    win_default = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    if os.path.exists(win_default):
        pytesseract.pytesseract.tesseract_cmd = win_default
        return win_default
    return None


def _extract_words_via_ocr(doc: fitz.Document, dpi: int = 150) -> tuple[list[WordBox], str, float]:
    tess_cmd = _configure_tesseract()
    if not tess_cmd:
        raise RuntimeError("Tesseract OCR binary is not installed on this server.")

    words: list[WordBox] = []
    text_parts: list[str] = []
    page_width = 595.0

    for page_idx, page in enumerate(doc):
        pix = None
        img = None
        try:
            pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
            img = Image.frombytes("L", [pix.width, pix.height], pix.samples)
            if page_idx == 0:
                page_width = float(pix.width)

            data = pytesseract.image_to_data(img, output_type=Output.DICT)
            n = len(data["text"])
            page_tokens: list[str] = []
            for i in range(n):
                txt = str(data["text"][i]).strip()
                if not txt:
                    continue
                conf_raw = data["conf"][i]
                try:
                    conf = float(conf_raw)
                except (ValueError, TypeError):
                    conf = 0.0
                if conf < 15:
                    continue
                x0 = float(data["left"][i])
                y0 = float(data["top"][i])
                w = float(data["width"][i])
                h = float(data["height"][i])
                words.append(WordBox(x0=x0, y0=y0, x1=x0 + w, y1=y0 + h, text=txt, page=page_idx))
                page_tokens.append(txt)
            text_parts.append(" ".join(page_tokens))
        finally:
            if img is not None:
                img.close()
            del img, pix

    return words, "\n".join(text_parts), page_width


def _extract_header_fields(
    lines: list[list[WordBox]],
    page_width: float,
) -> tuple[str | None, date | None, str | None, int | None]:
    po_number: str | None = None
    po_date: date | None = None
    vendor_name: str | None = None
    document_total_paise: int | None = None

    line_texts = [_line_text(ln) for ln in lines]

    # 1) PO Number
    po_num_inline = re.compile(
        r"(?:Purchase\s*Order\s*No\.?|PO\s*Number|P\.?O\.?\s*#|Order\s*No\.?)\s*[:\-]?\s*([A-Z]{1,6}[-/]\d{2,4}[-/]\d{1,6}|[A-Z0-9][A-Z0-9\-/]{3,})",
        re.IGNORECASE,
    )
    for idx, txt in enumerate(line_texts):
        m = po_num_inline.search(txt)
        if m:
            candidate = m.group(1).strip().rstrip(".,;:")
            if candidate.lower() not in {"order", "date", "currency", "number"}:
                po_number = candidate
                break
        # Check boxed header layout where label is above value
        if re.search(r"Purchase\s*Order\s*No\.?|PO\s*Number|Order\s*No\.?", txt, re.IGNORECASE):
            if idx + 1 < len(lines):
                next_txt = line_texts[idx + 1]
                m2 = re.search(r"\b([A-Z]{1,6}[-/]\d{2,4}[-/]\d{1,6})\b", next_txt)
                if m2:
                    po_number = m2.group(1).strip()
                    break

    # 2) PO Date
    date_pattern = r"(\d{1,2}[-/.]\d{1,2}[-/.]\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})"
    date_inline = re.compile(
        r"(?:PO\s*Date|Order\s*Date|Date)\s*[:\-]?\s*" + date_pattern,
        re.IGNORECASE,
    )
    for idx, txt in enumerate(line_texts):
        m = date_inline.search(txt)
        if m:
            try:
                po_date = parse_po_date(m.group(1))
                break
            except ValueError:
                pass
        if re.search(r"\b(?:PO\s*Date|Order\s*Date)\b", txt, re.IGNORECASE):
            if idx + 1 < len(lines):
                m2 = re.search(date_pattern, line_texts[idx + 1])
                if m2:
                    try:
                        po_date = parse_po_date(m2.group(1))
                        break
                    except ValueError:
                        pass

    # Fallback date search in header area (first 12 lines)
    if po_date is None:
        for txt in line_texts[:12]:
            m = re.search(date_pattern, txt)
            if m:
                try:
                    po_date = parse_po_date(m.group(1))
                    break
                except ValueError:
                    pass

    # 3) Vendor / Supplier
    for idx, ln in enumerate(lines):
        # Use only left-column words when header has two side-by-side blocks (e.g. Vendor vs Delivery, Supplier vs Deliver To)
        left_words = [w for w in ln if w.x0 < page_width * 0.50]
        left_txt = " ".join(w.text for w in left_words).strip()

        m_vendor = re.match(
            r"^(?:Vendor|Supplier)\s*[:\-]\s*(.+)$",
            left_txt,
            re.IGNORECASE,
        )
        if m_vendor:
            vendor_name = m_vendor.group(1).strip()
            break

        if re.match(r"^(?:SUPPLIER|VENDOR)\b", left_txt, re.IGNORECASE):
            if idx + 1 < len(lines):
                next_left = [w for w in lines[idx + 1] if w.x0 < page_width * 0.48]
                cand = " ".join(w.text for w in next_left).strip()
                if cand:
                    vendor_name = cand
                    break

    # 4) Document Total
    total_regex = re.compile(
        r"(?:PO\s*TOTAL|Grand\s*Total|Total\s*Amount|Net\s*Total)\s*[:\-]?\s*(?:₹|Rs\.?|INR)?\s*([\d,]+\.\d{1,2}|[\d,]+)",
        re.IGNORECASE,
    )
    for txt in reversed(line_texts):
        m = total_regex.search(txt)
        if m:
            try:
                document_total_paise = parse_money_to_paise(m.group(1))
                break
            except ValueError:
                pass

    return po_number, po_date, vendor_name, document_total_paise


def _find_table_columns(
    lines: list[list[WordBox]],
) -> tuple[int | None, dict[str, tuple[float, float]]]:
    """Locate the table header row and compute horizontal column bounds."""
    for idx, ln in enumerate(lines):
        joined = _line_text(ln).lower()
        has_desc = "description" in joined or "particulars" in joined
        has_qty = "qty" in joined or "quantity" in joined
        has_amount = "amount" in joined or "total" in joined
        if has_desc and has_qty and has_amount:
            # Determine anchor x0 for each column from header words
            anchors: list[tuple[str, float]] = []
            i = 0
            while i < len(ln):
                w = ln[i]
                low = w.text.lower().strip(".:()")
                nxt = ln[i + 1].text.lower().strip(".:()") if i + 1 < len(ln) else ""
                if low in {"sr", "sr.", "s.no", "sno"}:
                    anchors.append(("sr", w.x0))
                elif low == "sku":
                    anchors.append(("sku", w.x0))
                elif low == "item" and nxt == "code":
                    anchors.append(("sku", w.x0))
                    i += 1
                elif low == "item" and nxt == "description":
                    anchors.append(("description", w.x0))
                    i += 1
                elif low in {"description", "particulars"}:
                    anchors.append(("description", w.x0))
                elif low in {"qty", "quantity"}:
                    anchors.append(("qty", w.x0))
                elif low == "unit" and nxt == "price":
                    anchors.append(("unit_price", w.x0))
                    i += 1
                elif low in {"rate", "price"}:
                    anchors.append(("unit_price", w.x0))
                elif low == "amount":
                    anchors.append(("amount", w.x0))
                i += 1

            # Deduplicate keeping first occurrence and sort by x0
            seen: set[str] = set()
            unique_anchors: list[tuple[str, float]] = []
            for name, x in sorted(anchors, key=lambda a: a[1]):
                if name not in seen:
                    seen.add(name)
                    unique_anchors.append((name, x))

            if {"sku", "description", "qty", "unit_price", "amount"}.issubset(seen):
                bounds: dict[str, tuple[float, float]] = {}
                for pos, (name, x_start) in enumerate(unique_anchors):
                    if pos == 0:
                        left = 0.0
                    else:
                        prev_x = unique_anchors[pos - 1][1]
                        # Slightly favor right-aligned numeric columns on the left side
                        if name in {"qty", "unit_price", "amount"}:
                            left = prev_x + (x_start - prev_x) * 0.65
                        else:
                            left = (prev_x + x_start) / 2.0

                    if pos == len(unique_anchors) - 1:
                        right = 1e9
                    else:
                        next_name, next_x = unique_anchors[pos + 1]
                        if next_name in {"qty", "unit_price", "amount"}:
                            right = x_start + (next_x - x_start) * 0.65
                        else:
                            right = (x_start + next_x) / 2.0

                    bounds[name] = (left, right)
                return idx, bounds
    return None, {}


def _parse_numeric_token(text: str) -> Decimal | None:
    cleaned = re.sub(r"(?i)(?:₹|rs\.?|inr)", "", text)
    cleaned = cleaned.replace(",", "").strip()
    if not cleaned or not re.fullmatch(r"\d+(?:\.\d{1,4})?", cleaned):
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _extract_line_items(
    lines: list[list[WordBox]],
    header_idx: int,
    bounds: dict[str, tuple[float, float]],
) -> list[ParsedLineItem]:
    items: list[ParsedLineItem] = []
    stop_pattern = re.compile(
        r"^(?:PO\s*TOTAL|Grand\s*Total|Amount\s+in\s+words|Terms\s*:|Notes\s*:|Authorised\s+Signatory|For\s+PEP)",
        re.IGNORECASE,
    )

    for ln in lines[header_idx + 1:]:
        full_txt = _line_text(ln)
        if not full_txt:
            continue
        if stop_pattern.search(full_txt):
            break

        cols: dict[str, list[str]] = {k: [] for k in bounds}
        for w in ln:
            assigned = False
            # Assign by word center (or x0 for left-aligned text columns)
            for col_name, (left, right) in bounds.items():
                pos = w.x0 if col_name in {"sr", "sku", "description"} else w.xc
                if left <= pos < right:
                    cols[col_name].append(w.text)
                    assigned = True
                    break
            if not assigned:
                # Fallback nearest column
                nearest = min(
                    bounds.items(),
                    key=lambda kv: min(abs(w.xc - kv[1][0]), abs(w.xc - kv[1][1])),
                )[0]
                cols[nearest].append(w.text)

        sku_str = " ".join(cols.get("sku", [])).strip()
        desc_str = " ".join(cols.get("description", [])).strip()
        qty_str = " ".join(cols.get("qty", [])).strip()
        rate_str = " ".join(cols.get("unit_price", [])).strip()
        amt_str = " ".join(cols.get("amount", [])).strip()

        qty_val = _parse_numeric_token(qty_str)
        try:
            rate_paise = parse_money_to_paise(rate_str) if rate_str else None
        except ValueError:
            rate_paise = None
        try:
            amt_paise = parse_money_to_paise(amt_str) if amt_str else None
        except ValueError:
            amt_paise = None

        if qty_val is not None and rate_paise is not None and amt_paise is not None:
            items.append(
                ParsedLineItem(
                    sku=sku_str,
                    description=desc_str,
                    quantity=qty_val,
                    unit_price_paise=rate_paise,
                    line_total_paise=amt_paise,
                )
            )
        elif desc_str and not sku_str and qty_val is None and rate_paise is None and items:
            # Continuation line for wrapped description (e.g. "and Walnut Shell 250g")
            items[-1].description = f"{items[-1].description} {desc_str}".strip()

    return items


def parse_po_pdf(pdf_bytes: bytes) -> ParsedPOResult:
    """Extract PO header, totals, and line items from a PDF, falling back to OCR if enabled."""
    settings = get_settings()
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        logger.warning("Failed to open uploaded PDF: %s", exc)
        return ParsedPOResult(
            extraction_method="manual",
            readable=False,
            notes="Uploaded file could not be opened as a valid PDF. Please enter details manually.",
        )

    try:
        if len(doc) == 0:
            return ParsedPOResult(
                extraction_method="manual",
                readable=False,
                notes="PDF has zero pages. Please enter details manually.",
            )

        raw_text = "\n".join(page.get_text("text") for page in doc)
        text_ok, reason = is_text_readable(raw_text)

        if text_ok:
            words, page_width = _extract_words_from_text_layer(doc)
            lines = _group_words_into_lines(words, y_tolerance=5.0)
            po_number, po_date, vendor_name, doc_total = _extract_header_fields(lines, page_width)
            header_idx, bounds = _find_table_columns(lines)
            line_items = (
                _extract_line_items(lines, header_idx, bounds)
                if header_idx is not None
                else []
            )
            return ParsedPOResult(
                po_number=po_number,
                po_date=po_date,
                vendor_name=vendor_name,
                document_total_paise=doc_total,
                line_items=line_items,
                extraction_method="text_layer",
                readable=True,
                notes=None if line_items else "Header extracted; line-item table could not be parsed automatically.",
            )

        # Text layer is missing or garbled -> attempt OCR if enabled
        if settings.enable_ocr:
            if len(doc) > settings.ocr_max_pages:
                raise OCRProcessingError(
                    f"Unreadable/scanned PDF has {len(doc)} pages, which exceeds the {settings.ocr_max_pages}-page OCR limit. "
                    f"Please split the document into {settings.ocr_max_pages} pages or fewer, or enter the PO details manually."
                )

            ocr_dpi = max(72, settings.ocr_dpi)
            ocr_y_tolerance = round(14.0 * (ocr_dpi / 250.0), 1)
            try:
                ocr_words, ocr_text, page_width = _extract_words_via_ocr(doc, dpi=ocr_dpi)
            except Exception as exc:
                logger.warning("OCR extraction unavailable or failed: %s", exc)
                raise OCRProcessingError(
                    "OCR extraction failed for this unreadable PDF. Please try again or enter the PO details manually."
                ) from exc

            ocr_ok, ocr_reason = is_text_readable(ocr_text)
            if ocr_ok:
                lines = _group_words_into_lines(ocr_words, y_tolerance=ocr_y_tolerance)
                po_number, po_date, vendor_name, doc_total = _extract_header_fields(lines, page_width)
                header_idx, bounds = _find_table_columns(lines)
                line_items = (
                    _extract_line_items(lines, header_idx, bounds)
                    if header_idx is not None
                    else []
                )
                return ParsedPOResult(
                    po_number=po_number,
                    po_date=po_date,
                    vendor_name=vendor_name,
                    document_total_paise=doc_total,
                    line_items=line_items,
                    extraction_method="ocr",
                    readable=True,
                    notes=f"Text layer unreadable ({reason}). Extracted using OCR.",
                )

            logger.info("OCR text not readable: %s", ocr_reason)
            raise OCRProcessingError(
                "OCR could not read usable PO text from this PDF. Please upload a clearer scan or enter the PO details manually."
            )

        return ParsedPOResult(
            extraction_method="manual",
            readable=False,
            notes=(
                "This PDF cannot be read automatically (scan or garbled text layer). "
                "Please enter the PO details manually."
            ),
        )
    finally:
        doc.close()
