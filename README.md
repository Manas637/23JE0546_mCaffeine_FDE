# PEP Brands Purchase Order (PO) Approval Portal

- **Admission Number:** `23JE0546`
- **Full Name:** `Manas`
- **Live URL:** https://pep-brands-po-portal.onrender.com/
- **GitHub Repository:** https://github.com/Manas637/23JE0546_mCaffeine_FDE

---

## 1. Overview & Implemented Scope

This internal web application replaces PEP Brands' (mCaffeine & HYPHEN) manual inbox-and-spreadsheet Purchase Order workflow with a server-enforced approval portal, PostgreSQL persistence, private object storage for original PDFs, and automated PO extraction.

### Completed Parts
- **Core A (Compulsory):** Username/email + password login with Argon2id hashing (`argon2-cffi`), JWT sessions (`HttpOnly`, `SameSite=Lax`, `Secure` in production) + Bearer header support, strict server-side role & ownership checks, atomic `DRAFT -> SUBMITTED -> APPROVED / REJECTED -> SUBMITTED` transitions, and an append-only action history audit log.
- **Core B (Compulsory):** Public Docker deployment on Render (`Dockerfile`, `.dockerignore`, and `render.yaml`), hosted Supabase PostgreSQL with DB-level `UNIQUE` constraint on `po_number`, PgBouncer Transaction Pooler compatibility (`prepare_threshold=None`), fail-fast production environment validation, Supabase Storage private bucket (`po-pdfs`) with 300s signed URLs, `/health` DB probe, timestamped structured logs without stack traces, and `.env.example`.
- **Part 1 — L1 & L2 (Digital PDFs):** Reads digital PDF text layers (chunk-bounded up to 5 MB), extracts header fields (`PO Number`, `PO Date` stored as ISO `YYYY-MM-DD` and displayed as `DD-MM-YYYY`, `Vendor`, `PO Total`) and line-item tables (including multi-line wrapped descriptions), runs all 5 server-side checks, highlights failed fields in an editable review form, and saves/displays `extraction_method`.
- **Optional OCR Challenge (`sample_4_garbled.pdf`):** Automatically detects garbled/missing text layers and runs Tesseract OCR at 150 DPI grayscale (`extraction_method = "ocr"`), handling the boxed header grid, `Purchase Order No.` / `Order Date` labels, `Sr.` column, `Rs.` amounts, and `Grand Total` line, then runs all 5 server-side validation checks. When OCR is disabled (`ENABLE_OCR=false`), garbled/scanned PDFs cleanly fall back to `manual` entry without polluting the form with garbage.
- **AI Session & Disclosure (Compulsory):** Privacy-redacted exports of the primary Google Antigravity development session and a separate disclosure of supplementary ChatGPT guidance are in [ai-session/README.md](ai-session/README.md).

---

## 2. Test Logins

Seeded automatically on startup by `backend/app/seed.py`:

| Username | Email | Password | Role(s) | Purpose |
|---|---|---|---|---|
| `creator1` | `creator1@pepbrands.internal` | `Creator1@2026` | `CREATOR` | Uploads/creates POs and submits for approval |
| `creator2` | `creator2@pepbrands.internal` | `Creator2@2026` | `CREATOR` | Verifies creators cannot view or edit each other's POs |
| `approver1` | `approver1@pepbrands.internal` | `Approver1@2026` | `APPROVER` | Reviews `SUBMITTED` POs and approves or rejects with reason |
| `lead1` | `lead1@pepbrands.internal` | `Lead1@2026` | `CREATOR`, `APPROVER` | Verifies nobody can approve or reject their own PO |

---

## 3. Architecture, Deployment & Request Journey

```mermaid
flowchart LR
    B["Browser (React + Vite SPA)"] -->|"1. HTTPS + HttpOnly Cookie / Bearer JWT"| API["FastAPI Backend (Render Docker Web Service)"]
    API -->|"2. Upload original PDF (private bucket)"| ST["Supabase Storage (po-pdfs)"]
    API -->|"3. Parse text layer (PyMuPDF) / OCR (Tesseract)"| PARSER["PDF Parser & Server Checks"]
    PARSER -->|"4. Persist PO, line items, history (paise & ISO dates)"| DB[("Supabase PostgreSQL")]
    API -->|"5. JSON Draft + Validation Summary"| B
```

### Upload Request Journey (`POST /api/pos/upload`)
1. **Browser:** Creator selects a `.pdf` (`<= 5 MB`) and clicks **Upload PO PDF**; `frontend/src/api.ts` sends `multipart/form-data` with session cookie credentials to `POST /api/pos/upload`.
2. **Backend Auth & Validation:** FastAPI validates the JWT session (`get_current_user`), verifies the `CREATOR` role, checks the `.pdf` extension/MIME type, reads in bounded 64 KB chunks to reject `> 5 MB` payloads with `413` before buffering large files in RAM, and verifies the `%PDF` magic bytes.
3. **Object Storage:** `SupabaseStorageClient.upload_pdf` normalizes `SUPABASE_URL` to the project origin and streams the raw PDF bytes into the private `po-pdfs` bucket under `pos/<user_id>/<uuid>_<filename>` (never written to the server disk).
4. **Extraction & Checks:** `parse_po_pdf` inspects the text layer with PyMuPDF (`fitz`). If readable (`text_layer`), it groups word bounding boxes into rows/columns to extract header + line items (merging wrapped descriptions). If empty or garbled, it renders pages at 150 DPI grayscale and runs Tesseract OCR (`ocr`, up to `OCR_MAX_PAGES=5` pages, bounded by `OCR_MAX_CONCURRENT=1`), or falls back to `manual` entry when OCR is disabled (while unreadable/oversized OCR uploads return `422` and clean up Storage).
5. **Database:** `PurchaseOrder`, `POLineItem` (money stored as integer paise, dates as ISO `YYYY-MM-DD`), and `POActionHistory` (`CREATED`) are persisted in Supabase PostgreSQL. If the extracted `po_number` collides with the DB `UNIQUE` constraint, the draft is saved with `po_number = NULL` and a persistent `DUPLICATE_PO_NUMBER` validation error is flagged without leaking the existing PO's owner or contents.
6. **Response:** The backend returns the `PODetailOut` JSON with server validation flags (`can_submit`, per-field issues), and the browser opens `#/pos/<id>` with failed fields highlighted in red.

### Render & Supabase Deployment Notes (Free Tier)
- **Render Web Service (`render.yaml`):** Multi-stage Docker build (`Dockerfile`) builds the Vite frontend into `backend/static/`, installs `tesseract-ocr`, and starts Uvicorn with `--proxy-headers --forwarded-allow-ips=*`, `ENVIRONMENT=production`, and `COOKIE_SECURE=true`.
- **Supabase:** Uses Supabase PostgreSQL (Transaction/Session Pooler with `sslmode=require` and `prepare_threshold=None`) and a **private** `po-pdfs` Storage bucket accessed via `SUPABASE_SERVICE_ROLE_KEY` and 300s signed URLs.
- **Free-Tier Behavior:**
  - Render free instances sleep after ~15 minutes of inactivity; the first request after idle takes ~30–60 seconds to wake up, and RAM is capped at 512 MB.
  - Supabase free projects pause after ~7 days of inactivity; if paused, open the Supabase Dashboard for the project and click **Restore project** to bring the database and Storage back online.

---

## 4. Readable vs. Unreadable PDF Detection & OCR

- **How readability is decided (`is_text_readable` in `backend/app/pdf_parser.py`):**
  1. Require at least 25 non-whitespace characters (catches pure image scans).
  2. Compute `allowed_ratio` (standard printable ASCII + `₹`) and `alnum_ratio` (ASCII alphanumeric characters).
  3. Count recognized PO domain keywords (`purchase`, `order`, `po`, `vendor`, `supplier`, `qty`, `quantity`, `total`, `amount`, `date`, `sku`, `description`, `rate`, `price`, `item`).
  4. If `allowed_ratio < 0.85` or `alnum_ratio < 0.45` or `keyword_hits < 2`, the text layer is classified as **garbled** (as happens on `sample_4_garbled.pdf`, where `allowed_ratio ≈ 0.11` and `keyword_hits = 0`).
- **How Optional OCR works (`_extract_words_via_ocr`):**
  - Renders each page to a 150 DPI grayscale image via PyMuPDF (with `OMP_THREAD_LIMIT=1` and per-page pixmap/image cleanup) and extracts word-level bounding boxes via `pytesseract.image_to_data`.
  - Feeds the OCR `WordBox` list through the exact same layout-aware header & dynamic column table parser and the exact same 5 server-side validation checks.
- **Where OCR can fail:**
  - Heavily skewed/rotated phone photos without deskewing, low-contrast thermal prints, handwritten notes, or multi-column tables with missing grid alignment. In those cases, the user can edit any misread field directly in the review form or enter details manually, and server math checks catch misread digits (`8` vs `3`, `0` vs `O`) before submission.

---

## 5. Authorization Rules & Status Codes (`401` / `403` / `404` / `409`)

- **`401 Unauthorized`:** Missing, malformed, or expired JWT cookie/Bearer token (`get_current_user` in `backend/app/auth.py:73-100`).
- **`403 Forbidden` (chosen over `404` for unauthorized access):**
  - Why `403`: Primary keys are non-sequential UUIDs (preventing ID enumeration), and returning `403` gives clear, auditable RBAC error responses during internal testing and API verification.
  - Only `CREATOR` can upload or create POs (`upload_po_pdf` at `backend/app/routers/pos.py:280-289`, `create_manual_po` at `459-469`).
  - Creators can only open, edit, submit, or discard their own POs (`_assert_can_view_po` at `backend/app/routers/pos.py:87-98`, `_assert_can_edit_po` at `100-110`, `submit_po` at `608-619`, `discard_draft_po` at `805-817`).
  - Approvers cannot view other creators' `DRAFT`s (`92-98`), cannot edit PO contents (`101-105`), and cannot approve/reject POs they created (`approve_po` at `684-688`, `reject_po` at `738-742`).
  - Only `APPROVER` can approve or reject (`approve_po` at `677-681`, `reject_po` at `724-728`).
- **`404 Not Found`:** PO UUID does not exist in the database (`_load_po` at `backend/app/routers/pos.py:69-84`).
- **`409 Conflict`:** Duplicate `po_number` hitting the DB unique constraint (`480-485`, `587-592`, `626-630`), editing a locked (`SUBMITTED`/`APPROVED`) PO (`106-110`), discarding a non-`DRAFT` PO (`818-822`), or approving/rejecting a non-`SUBMITTED` PO via atomic `UPDATE ... WHERE id = ? AND status = 'SUBMITTED'` (`690-702`, `744-755`).

---

## 6. Key Decisions, Libraries & Messiness Handled

- **Starter Template:** None — both the FastAPI backend and React/Vite frontend were built from scratch using the libraries below.
- **Backend:** FastAPI, SQLAlchemy 2.0, `psycopg` (PostgreSQL), `argon2-cffi` (Argon2id password hashing), `PyJWT`, `PyMuPDF` (`fitz`), `pytesseract`, `httpx`.
- **Frontend:** React 19, TypeScript, Vite 6, Tailwind CSS v4, `lucide-react` (built into `backend/static/` so API and UI share one origin with `HttpOnly` cookies and zero CORS issues).
- **Money & Dates:** All monetary amounts are parsed from `₹`, `Rs.`, `INR`, and Indian comma formats (`1,24,500.00`) into exact integer **paise** (`BIGINT`); floats are never used for currency. Quantities are formatted in fixed-point decimal notation (`500`, `12.5`) without scientific notation. Dates accept `DD-MM-YYYY`, `DD/MM/YYYY`, `DD.MM.YYYY`, `DD Mon YYYY`, and ISO `YYYY-MM-DD`, stored as SQL `DATE` (`YYYY-MM-DD`) and rendered as `DD-MM-YYYY`.
- **Messiness handled:** Multi-line wrapped item descriptions (`sample_1` / `sample_3`), varying header labels (`PO Number`, `P.O. #`, `Purchase Order No.`, `Order Date`, `PO Date`, `Vendor`, `SUPPLIER`), extra `Sr.` column (`sample_4`), and garbled font encodings (`sample_4`).

### Known Limitations & Next Steps
- Line-item tables spanning across multiple pages with repeated headers are not yet merged across page boundaries.
- Taxes/GST/freight summary lines between subtotal and grand total are not modeled as separate fields yet.
- Schema creation currently uses `Base.metadata.create_all` rather than versioned Alembic migrations; future column changes will require Alembic migrations or explicit `ALTER TABLE` statements on Supabase PostgreSQL.
- Next steps: add Alembic versioned migrations, OpenCV/PIL deskewing before OCR for tilted phone scans, and automated Playwright E2E browser tests.

---

## 7. Run Locally & Test

### Prerequisites
- Python 3.12+ (or 3.14), Node.js 20+, and optional `tesseract-ocr` on `PATH` (or `TESSERACT_CMD` in `.env`).

### Setup & Run
```bash
# 1. Configure environment (root .env or backend/.env; never commit .env)
cp .env.example .env

# 2. Backend
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r backend/requirements.txt

# 3. Frontend build (serves from FastAPI)
cd frontend
npm install
npm run build
cd ..

# 4. Run server (auto-creates tables & seeds the 4 test users)
PYTHONPATH=backend uvicorn app.main:app --host 0.0.0.0 --port 8000
```

### Run Tests
```bash
.venv\Scripts\python.exe -m pytest backend/tests -v
```
All 23 tests (using portable fixtures in `backend/tests/fixtures/`) cover `/health` (200 & 503), `401` unauthenticated & tampered JWT checks, creator isolation, `lead1` self-approval block, `APPROVED` lock & `409` duplicate/double-approve, upload validation (empty, non-PDF, invalid extension, `> 5 MB` `413`), duplicate PO persistence across reloads, `Content-Disposition` filename sanitization, draft discard rules, `StorageError` `502` handling, `sample_1_digital.pdf`, `sample_2_mismatch.pdf`, `sample_3_resent.pdf`, `sample_4_garbled.pdf` (OCR on & off), empty line-item check (`Line items not checked`), fixed-point quantity formatting, Supabase URL origin normalization, fail-fast production config validation, OCR page-limit & failure Storage cleanup, delete-failure `422` preservation, post-commit serialization non-deletion of Storage, `/health` responsiveness during concurrent OCR, and `OCR_MAX_CONCURRENT` semaphore bounding.
