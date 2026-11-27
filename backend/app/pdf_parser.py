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


def parse_po_pdf(pdf_bytes: bytes) -> ParsedPOResult:
    """Extract readable text-layer words from a PDF, rejecting scans or garbled text."""
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        logger.warning("Failed to open uploaded PDF: %s", exc)
        return ParsedPOResult(
            extraction_method="manual",
            readable=False,
            notes="Uploaded file could not be opened as a valid PDF. Please enter details manually.",
        )

    if len(doc) == 0:
        return ParsedPOResult(
            extraction_method="manual",
            readable=False,
            notes="PDF has zero pages. Please enter details manually.",
        )

    raw_text = "\n".join(page.get_text("text") for page in doc)
    text_ok, _ = is_text_readable(raw_text)
    if text_ok:
        words, page_width = _extract_words_from_text_layer(doc)
        _group_words_into_lines(words, y_tolerance=5.0)
        return ParsedPOResult(extraction_method="text_layer", readable=True)

    return ParsedPOResult(
        extraction_method="manual",
        readable=False,
        notes=(
            "This PDF cannot be read automatically (scan or garbled text layer). "
            "Please enter the PO details manually."
        ),
    )
