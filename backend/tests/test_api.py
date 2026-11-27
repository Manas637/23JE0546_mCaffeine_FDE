import os
from pathlib import Path

os.environ["TESTING"] = "true"
os.environ["DATABASE_URL"] = "sqlite:///./test_po_portal.db"
os.environ["JWT_SECRET"] = "test-secret-key-for-pytest-only-32bytes"

import pytest
from fastapi.testclient import TestClient

from app.db import Base, SessionLocal, engine
from app.main import app
from app.seed import ensure_test_users


SAMPLES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def reset_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        ensure_test_users(db)
    finally:
        db.close()
    yield


client = TestClient(app)


def login_headers(username: str, password: str) -> dict[str, str]:
    resp = client.post(
        "/api/auth/login", json={"identifier": username, "password": password}
    )
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_health_ok():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_health_returns_503_when_db_unreachable(monkeypatch):
    import app.main as main_mod

    monkeypatch.setattr(main_mod, "check_db_health", lambda: (False, "Database unreachable"))
    resp = client.get("/health")
    assert resp.status_code == 503
    assert resp.json()["status"] == "error"


def test_approver_cannot_edit_po_contents():
    c1 = login_headers("creator1", "Creator1@2026")
    a1 = login_headers("approver1", "Approver1@2026")
    r = client.post(
        "/api/pos",
        headers=c1,
        json={
            "po_number": "PO-2026-300",
            "po_date": "15-11-2026",
            "vendor_name": "Vendor X",
            "document_total": "500",
            "line_items": [
                {"sku": "S1", "description": "Item", "quantity": 5, "unit_price": "100", "line_total": "500"}
            ],
        },
    )
    po_id = r.json()["id"]
    assert client.post(f"/api/pos/{po_id}/submit", headers=c1).status_code == 200
    assert (
        client.put(
            f"/api/pos/{po_id}",
            headers=a1,
            json={"vendor_name": "Hacked", "line_items": []},
        ).status_code
        == 403
    )


def test_spa_serves_index_and_api_404():
    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert "PEP Brands" in root_resp.text
    assert client.get("/api/does-not-exist").status_code == 404


def test_unauthenticated_returns_401():
    assert client.get("/api/pos").status_code == 401
    assert client.post("/api/pos", json={}).status_code == 401


def test_creator_isolation_and_approval_rules():
    c1 = login_headers("creator1", "Creator1@2026")
    c2 = login_headers("creator2", "Creator2@2026")
    a1 = login_headers("approver1", "Approver1@2026")
    lead = login_headers("lead1", "Lead1@2026")

    # Creator1 creates a valid PO
    create_resp = client.post(
        "/api/pos",
        headers=c1,
        json={
            "po_number": "PO-2026-100",
            "po_date": "15-11-2026",
            "vendor_name": "ABC Industries",
            "document_total": "₹60,000.00",
            "line_items": [
                {
                    "sku": "MC-001",
                    "description": "Body Wash 200ml",
                    "quantity": 500,
                    "unit_price": "120.00",
                    "line_total": "60000.00",
                }
            ],
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    po_id = create_resp.json()["id"]
    assert create_resp.json()["po_date"] == "2026-11-15"
    assert create_resp.json()["po_date_display"] == "15-11-2026"

    # Creator2 cannot view or edit Creator1's PO
    assert client.get(f"/api/pos/{po_id}", headers=c2).status_code == 403
    assert client.put(f"/api/pos/{po_id}", headers=c2, json={"line_items": []}).status_code == 403
    assert client.get("/api/pos", headers=c2).json() == []

    # Approver1 cannot see DRAFTs and cannot approve a DRAFT
    assert client.get(f"/api/pos/{po_id}", headers=a1).status_code == 403
    assert client.post(f"/api/pos/{po_id}/approve", headers=a1).status_code == 409

    # Creator1 cannot approve their own PO
    assert client.post(f"/api/pos/{po_id}/approve", headers=c1).status_code == 403

    # Creator1 submits PO -> SUBMITTED
    sub_resp = client.post(f"/api/pos/{po_id}/submit", headers=c1)
    assert sub_resp.status_code == 200
    assert sub_resp.json()["status"] == "SUBMITTED"

    # Creator1 cannot edit a SUBMITTED PO
    assert (
        client.put(
            f"/api/pos/{po_id}",
            headers=c1,
            json={"vendor_name": "Tampered", "line_items": []},
        ).status_code
        == 409
    )

    # Approver1 rejects with empty reason -> 400/422
    assert (
        client.post(f"/api/pos/{po_id}/reject", headers=a1, json={"reason": "   "}).status_code
        == 400
    )

    # Approver1 rejects with valid reason -> REJECTED
    rej_resp = client.post(
        f"/api/pos/{po_id}/reject",
        headers=a1,
        json={"reason": "Rate mismatch with vendor quote"},
    )
    assert rej_resp.status_code == 200
    assert rej_resp.json()["status"] == "REJECTED"

    # Creator1 edits and resubmits -> SUBMITTED
    edit_resp = client.put(
        f"/api/pos/{po_id}",
        headers=c1,
        json={
            "po_number": "PO-2026-100",
            "po_date": "2026-11-15",
            "vendor_name": "ABC Industries",
            "document_total": "50000",
            "line_items": [
                {
                    "sku": "MC-001",
                    "description": "Body Wash 200ml",
                    "quantity": 500,
                    "unit_price": "100.00",
                    "line_total": "50000.00",
                }
            ],
        },
    )
    assert edit_resp.status_code == 200
    resub_resp = client.post(f"/api/pos/{po_id}/submit", headers=c1)
    assert resub_resp.status_code == 200
    assert resub_resp.json()["status"] == "SUBMITTED"

    # Approver1 approves -> APPROVED
    app_resp = client.post(f"/api/pos/{po_id}/approve", headers=a1)
    assert app_resp.status_code == 200
    assert app_resp.json()["status"] == "APPROVED"

    # Second approve on APPROVED PO -> 409
    assert client.post(f"/api/pos/{po_id}/approve", headers=lead).status_code == 409

    # Action history has CREATED, SUBMITTED, REJECTED, EDITED, RESUBMITTED, APPROVED
    actions = [h["action"] for h in app_resp.json()["action_history"]]
    assert actions == ["CREATED", "SUBMITTED", "REJECTED", "EDITED", "RESUBMITTED", "APPROVED"]


def test_lead_cannot_approve_own_po():
    lead = login_headers("lead1", "Lead1@2026")
    a1 = login_headers("approver1", "Approver1@2026")

    r = client.post(
        "/api/pos",
        headers=lead,
        json={
            "po_number": "PO-2026-200",
            "po_date": "16/11/2026",
            "vendor_name": "Lead Vendor",
            "document_total": "1000",
            "line_items": [
                {
                    "sku": "SKU-1",
                    "description": "Item",
                    "quantity": 10,
                    "unit_price": "100",
                    "line_total": "1000",
                }
            ],
        },
    )
    assert r.status_code == 201
    po_id = r.json()["id"]
    assert client.post(f"/api/pos/{po_id}/submit", headers=lead).status_code == 200

    # Lead1 has APPROVER role, yet MUST be blocked from approving/rejecting own PO
    assert client.post(f"/api/pos/{po_id}/approve", headers=lead).status_code == 403
    assert (
        client.post(f"/api/pos/{po_id}/reject", headers=lead, json={"reason": "No"}).status_code
        == 403
    )

    # Another approver CAN approve it
    assert client.post(f"/api/pos/{po_id}/approve", headers=a1).status_code == 200


@pytest.mark.skipif(not SAMPLES_DIR.exists(), reason="Sample PDFs not found")
def test_sample_pdfs_upload_checks_and_ocr():
    c1 = login_headers("creator1", "Creator1@2026")
    c2 = login_headers("creator2", "Creator2@2026")

    # 1) sample_1_digital.pdf -> L1 + L2 + all checks pass
    with open(SAMPLES_DIR / "sample_1_digital.pdf", "rb") as f:
        r1 = client.post("/api/pos/upload", headers=c1, files={"file": ("sample_1_digital.pdf", f, "application/pdf")})
    assert r1.status_code == 201, r1.text
    d1 = r1.json()
    assert d1["po_number"] == "PO-2026-001"
    assert d1["po_date"] == "2026-11-15"
    assert d1["vendor_name"] == "ABC Industries"
    assert d1["extraction_method"] == "text_layer"
    assert len(d1["line_items"]) == 5
    assert "and Walnut Shell 250g" in d1["line_items"][3]["description"]
    assert d1["validation"]["can_submit"] is True

    # 2) sample_2_mismatch.pdf -> PO maths fail, submit blocked
    with open(SAMPLES_DIR / "sample_2_mismatch.pdf", "rb") as f:
        r2 = client.post("/api/pos/upload", headers=c1, files={"file": ("sample_2_mismatch.pdf", f, "application/pdf")})
    assert r2.status_code == 201
    d2 = r2.json()
    assert d2["po_number"] == "PO-2026-003"
    assert d2["validation"]["totals_match"] is False
    assert d2["validation"]["can_submit"] is False
    assert client.post(f"/api/pos/{d2['id']}/submit", headers=c1).status_code == 400

    # 3) sample_3_resent.pdf by creator2 -> duplicate PO-2026-001 blocked without leaking creator1's PO
    with open(SAMPLES_DIR / "sample_3_resent.pdf", "rb") as f:
        r3 = client.post("/api/pos/upload", headers=c2, files={"file": ("sample_3_resent.pdf", f, "application/pdf")})
    assert r3.status_code == 201
    d3 = r3.json()
    assert d3["po_number"] is None
    assert d3["validation"]["no_duplicate_po_number"] is False
    assert d3["validation"]["can_submit"] is False
    dup_issues = [i["message"] for i in d3["validation"]["issues"] if i["code"] == "DUPLICATE_PO_NUMBER"]
    assert dup_issues and "creator1" not in dup_issues[0] and "ABC" not in dup_issues[0]

    # Updating another PO to PO-2026-001 also returns 409 from DB unique constraint
    dup_update = client.put(
        f"/api/pos/{d3['id']}",
        headers=c2,
        json={
            "po_number": "PO-2026-001",
            "po_date": "15-11-2026",
            "vendor_name": "Test",
            "document_total": "100",
            "line_items": [{"sku": "A", "description": "B", "quantity": 1, "unit_price": "100", "line_total": "100"}],
        },
    )
    assert dup_update.status_code == 409

    # 4) sample_4_garbled.pdf -> detected as garbled text layer and parsed via OCR
    with open(SAMPLES_DIR / "sample_4_garbled.pdf", "rb") as f:
        r4 = client.post("/api/pos/upload", headers=c1, files={"file": ("sample_4_garbled.pdf", f, "application/pdf")})
    assert r4.status_code == 201
    d4 = r4.json()
    assert d4["extraction_method"] == "ocr"
    assert d4["po_number"] == "PO-2026-005"
    assert d4["po_date"] == "2026-11-22"
    assert d4["vendor_name"] == "Green Leaf Naturals"
    assert len(d4["line_items"]) == 4
    assert d4["validation"]["can_submit"] is True

    # PDF download works for owner and fails 403 for other creator
    assert client.get(f"/api/pos/{d4['id']}/pdf", headers=c1).status_code == 200
    assert client.get(f"/api/pos/{d4['id']}/pdf", headers=c2).status_code == 403


def test_garbled_pdf_without_ocr_falls_back_to_manual(monkeypatch):
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "enable_ocr", False)
    c1 = login_headers("creator1", "Creator1@2026")
    with open(SAMPLES_DIR / "sample_4_garbled.pdf", "rb") as f:
        resp = client.post(
            "/api/pos/upload",
            headers=c1,
            files={"file": ("sample_4_garbled.pdf", f, "application/pdf")},
        )
    assert resp.status_code == 201
    data = resp.json()
    assert data["extraction_method"] == "manual"
    assert data["po_number"] is None
    assert data["vendor_name"] is None
    assert data["line_items"] == []
    assert "cannot be read automatically" in (data["extraction_notes"] or "").lower()


def test_no_line_items_shows_not_checked():
    c1 = login_headers("creator1", "Creator1@2026")
    r = client.post(
        "/api/pos",
        headers=c1,
        json={
            "po_number": "PO-2026-999",
            "po_date": "15-11-2026",
            "vendor_name": "Solo Vendor",
            "document_total": "1000",
            "line_items": [],
        },
    )
    assert r.status_code == 201
    data = r.json()
    assert data["validation"]["line_items_checked"] is False
    assert data["validation"]["can_submit"] is False
    assert any(i["code"] == "LINE_ITEMS_NOT_CHECKED" for i in data["validation"]["issues"])


def test_production_settings_fail_fast(monkeypatch):
    from pydantic import ValidationError
    from app.config import Settings

    for key in ("DATABASE_URL", "JWT_SECRET", "COOKIE_SECURE", "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"):
        monkeypatch.delenv(key, raising=False)

    # Missing/insecure production values must raise ValidationError
    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None, environment="production", testing=False)
    msg = str(exc_info.value)
    assert "DATABASE_URL" in msg
    assert "JWT_SECRET" in msg
    assert "COOKIE_SECURE" in msg
    assert "SUPABASE_URL" in msg
    assert "SUPABASE_SERVICE_ROLE_KEY" in msg

    # Valid production configuration succeeds
    valid = Settings(
        _env_file=None,
        environment="production",
        testing=False,
        database_url="postgresql+psycopg://user:pass@aws-0-ap-south-1.pooler.supabase.com:6543/postgres?sslmode=require",
        jwt_secret="a-very-strong-production-secret-at-least-32-chars",
        cookie_secure=True,
        supabase_url="https://exampleproject.supabase.co",
        supabase_service_role_key="sb_secret_example_service_role_key_value",
        supabase_storage_bucket="po-pdfs",
    )
    assert valid.is_production is True


def test_supabase_storage_strips_rest_v1_prefix_and_preserves_signed_urls(monkeypatch):
    import httpx
    from app.config import Settings
    from app.storage import SupabaseStorageClient

    fake_settings = Settings(
        _env_file=None,
        testing=False,
        supabase_url="https://demo-proj.supabase.co/rest/v1/",
        supabase_service_role_key="service-role-test-key",
        supabase_storage_bucket="po-pdfs",
    )
    sc = SupabaseStorageClient()
    monkeypatch.setattr(sc, "settings", fake_settings)

    recorded_calls: list[tuple[str, str, dict]] = []

    class FakeResp:
        def __init__(self, status_code: int, json_data=None, content: bytes = b""):
            self.status_code = status_code
            self._json = json_data
            self.content = content
            self.text = ""

        def json(self):
            return self._json

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, content=None, json=None):
            recorded_calls.append(("POST", url, headers or {}))
            if "/object/sign/" in url:
                return FakeResp(200, json_data={"signedURL": "/object/sign/po-pdfs/pos/u1/test.pdf?token=abc"})
            return FakeResp(200, json_data={"Key": "po-pdfs/pos/u1/test.pdf"})

        def get(self, url, headers=None):
            recorded_calls.append(("GET", url, headers or {}))
            return FakeResp(200, content=b"%PDF-1.4\n")

    monkeypatch.setattr(httpx, "Client", FakeClient)

    key = sc.build_object_key("user-1", "sample.pdf")
    assert key.startswith("pos/user-1/") and key.endswith("_sample.pdf")

    sc.upload_pdf(key, b"%PDF-1.4\n")
    signed_url = sc.create_signed_url(key, expires_in=300)
    downloaded = sc.download_pdf(key)

    assert downloaded == b"%PDF-1.4\n"
    assert signed_url == "https://demo-proj.supabase.co/storage/v1/object/sign/po-pdfs/pos/u1/test.pdf?token=abc"

    expected_object_url = f"https://demo-proj.supabase.co/storage/v1/object/po-pdfs/{key}"
    expected_sign_url = f"https://demo-proj.supabase.co/storage/v1/object/sign/po-pdfs/{key}"

    assert recorded_calls[0][0] == "POST" and recorded_calls[0][1] == expected_object_url
    assert recorded_calls[0][2]["Authorization"] == "Bearer service-role-test-key"
    assert recorded_calls[0][2]["apikey"] == "service-role-test-key"
    assert recorded_calls[1][0] == "POST" and recorded_calls[1][1] == expected_sign_url
    assert recorded_calls[2][0] == "GET" and recorded_calls[2][1] == expected_object_url
    assert all("/rest/v1" not in call[1] for call in recorded_calls)


def test_quantity_formatted_without_scientific_notation():
    from decimal import Decimal
    from app.validation import format_quantity

    assert format_quantity(Decimal("500.000")) == "500"
    assert format_quantity(Decimal("300.000")) == "300"
    assert format_quantity(Decimal("200.000")) == "200"
    assert format_quantity(Decimal("150.000")) == "150"
    assert format_quantity(Decimal("400.000")) == "400"
    assert format_quantity(Decimal("5E+2")) == "500"
    assert format_quantity(Decimal("1.5E+2")) == "150"
    assert format_quantity(Decimal("12.500")) == "12.5"
    assert format_quantity(Decimal("0.125")) == "0.125"

    # End-to-end API create, read (editable & submitted read-only), and edit with fractional + integer quantities
    c1 = login_headers("creator1", "Creator1@2026")
    a1 = login_headers("approver1", "Approver1@2026")
    create_resp = client.post(
        "/api/pos",
        headers=c1,
        json={
            "po_number": "PO-2026-500",
            "po_date": "15-11-2026",
            "vendor_name": "Scale Vendor",
            "document_total": "149450.00",
            "line_items": [
                {"sku": "MC-001", "description": "Item 1", "quantity": "500.000", "unit_price": "120.00", "line_total": "60000.00"},
                {"sku": "MC-014", "description": "Item 2", "quantity": "300.000", "unit_price": "95.00", "line_total": "28500.00"},
                {"sku": "HY-203", "description": "Item 3", "quantity": "200.000", "unit_price": "180.00", "line_total": "36000.00"},
                {"sku": "MC-027", "description": "Item 4", "quantity": "150.000", "unit_price": "150.00", "line_total": "22500.00"},
                {"sku": "MC-999", "description": "Frac", "quantity": "12.250", "unit_price": "200.00", "line_total": "2450.00"},
            ],
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    po = create_resp.json()
    assert [li["quantity"] for li in po["line_items"]] == ["500", "300", "200", "150", "12.25"]
    assert po["calculated_total"] == "149450.00"
    assert po["validation"]["can_submit"] is True

    # Edit a quantity and submit -> approver read-only view also shows normal decimal notation
    edit_resp = client.put(
        f"/api/pos/{po['id']}",
        headers=c1,
        json={
            "po_number": "PO-2026-500",
            "po_date": "15-11-2026",
            "vendor_name": "Scale Vendor",
            "document_total": "150000.00",
            "line_items": [
                {"sku": "MC-001", "description": "Item 1", "quantity": "400", "unit_price": "120.00", "line_total": "48000.00"},
                {"sku": "MC-014", "description": "Item 2", "quantity": "1020.00", "unit_price": "100.00", "line_total": "102000.00"},
            ],
        },
    )
    assert edit_resp.status_code == 200
    assert [li["quantity"] for li in edit_resp.json()["line_items"]] == ["400", "1020"]

    assert client.post(f"/api/pos/{po['id']}/submit", headers=c1).status_code == 200
    ro = client.get(f"/api/pos/{po['id']}", headers=a1).json()
    assert [li["quantity"] for li in ro["line_items"]] == ["400", "1020"]
    assert ro["calculated_total"] == "150000.00"


def test_pdf_upload_validation_empty_nonpdf_extension_and_size_limit(monkeypatch):
    from app.config import get_settings

    c1 = login_headers("creator1", "Creator1@2026")
    a1 = login_headers("approver1", "Approver1@2026")

    # Approver without CREATOR role cannot upload
    r_role = client.post(
        "/api/pos/upload",
        headers=a1,
        files={"file": ("test.pdf", b"%PDF-1.4\n", "application/pdf")},
    )
    assert r_role.status_code == 403

    # Empty file -> 400
    r_empty = client.post(
        "/api/pos/upload",
        headers=c1,
        files={"file": ("empty.pdf", b"", "application/pdf")},
    )
    assert r_empty.status_code == 400

    # Non-PDF bytes with .pdf extension -> 400
    r_sig = client.post(
        "/api/pos/upload",
        headers=c1,
        files={"file": ("fake.pdf", b"NOT_A_PDF_CONTENT", "application/pdf")},
    )
    assert r_sig.status_code == 400

    # Valid %PDF signature with invalid extension (even with application/pdf mime) -> 400
    r_ext = client.post(
        "/api/pos/upload",
        headers=c1,
        files={"file": ("payload.txt", b"%PDF-1.4\nvalid-header", "application/pdf")},
    )
    assert r_ext.status_code == 400

    # File exceeding MAX_PDF_SIZE_BYTES -> 413
    settings = get_settings()
    monkeypatch.setattr(settings, "max_pdf_size_bytes", 1024)
    oversized = b"%PDF-1.4\n" + (b"A" * 2048)
    r_big = client.post(
        "/api/pos/upload",
        headers=c1,
        files={"file": ("too_big.pdf", oversized, "application/pdf")},
    )
    assert r_big.status_code == 413

    # Valid PDF within limit still uploads cleanly -> 201
    monkeypatch.setattr(settings, "max_pdf_size_bytes", 5 * 1024 * 1024)
    with open(SAMPLES_DIR / "sample_1_digital.pdf", "rb") as f:
        r_ok = client.post(
            "/api/pos/upload",
            headers=c1,
            files={"file": ("sample_1_digital.pdf", f, "application/pdf")},
        )
    assert r_ok.status_code == 201
    assert r_ok.json()["po_number"] == "PO-2026-001"


def test_duplicate_po_persists_across_reload_and_clears_when_fixed():
    c1 = login_headers("creator1", "Creator1@2026")
    c2 = login_headers("creator2", "Creator2@2026")

    with open(SAMPLES_DIR / "sample_1_digital.pdf", "rb") as f:
        r1 = client.post("/api/pos/upload", headers=c1, files={"file": ("sample_1.pdf", f, "application/pdf")})
    assert r1.status_code == 201

    with open(SAMPLES_DIR / "sample_3_resent.pdf", "rb") as f:
        r3 = client.post("/api/pos/upload", headers=c2, files={"file": ("sample_3.pdf", f, "application/pdf")})
    assert r3.status_code == 201
    d3_id = r3.json()["id"]

    # Reloading via GET must preserve DUPLICATE_PO_NUMBER instead of degrading to REQUIRED_PO_NUMBER
    reloaded = client.get(f"/api/pos/{d3_id}", headers=c2)
    assert reloaded.status_code == 200
    v = reloaded.json()["validation"]
    assert v["no_duplicate_po_number"] is False
    assert any(i["code"] == "DUPLICATE_PO_NUMBER" for i in v["issues"])

    # Fixing PO number to a unique value clears duplicate issue and note
    fixed = client.put(
        f"/api/pos/{d3_id}",
        headers=c2,
        json={
            "po_number": "PO-2026-001-FIXED",
            "po_date": "15-11-2026",
            "vendor_name": "ABC Industries",
            "document_total": "254200.00",
            "line_items": [
                {"sku": "MC-001", "description": "Body Wash 200ml", "quantity": "500", "unit_price": "120.00", "line_total": "60000.00"},
                {"sku": "MC-014", "description": "Coffee Face Scrub 100g", "quantity": "300", "unit_price": "95.00", "line_total": "28500.00"},
                {"sku": "HY-203", "description": "Sunscreen SPF50 50ml", "quantity": "200", "unit_price": "180.00", "line_total": "36000.00"},
                {"sku": "MC-027", "description": "Coffee Body Scrub", "quantity": "150", "unit_price": "210.00", "line_total": "31500.00"},
                {"sku": "HY-118", "description": "Vitamin C Face Serum 30ml", "quantity": "400", "unit_price": "245.50", "line_total": "98200.00"},
            ],
        },
    )
    assert fixed.status_code == 200
    assert fixed.json()["validation"]["can_submit"] is True
    assert "Duplicate PO detected" not in (fixed.json()["extraction_notes"] or "")


def test_content_disposition_filename_sanitized_and_discard_draft_rules():
    c1 = login_headers("creator1", "Creator1@2026")
    c2 = login_headers("creator2", "Creator2@2026")
    a1 = login_headers("approver1", "Approver1@2026")

    # Malicious quotes/CRLF/path in filename must be sanitized in Content-Disposition
    with open(SAMPLES_DIR / "sample_1_digital.pdf", "rb") as f:
        r_up = client.post(
            "/api/pos/upload",
            headers=c1,
            files={"file": ('../../evil"\r\n;test.pdf', f, "application/pdf")},
        )
    assert r_up.status_code == 201
    po_id = r_up.json()["id"]

    r_pdf = client.get(f"/api/pos/{po_id}/pdf", headers=c1)
    assert r_pdf.status_code == 200
    disp = r_pdf.headers.get("content-disposition", "")
    assert "\r" not in disp and "\n" not in disp and ".." not in disp
    assert disp.startswith('inline; filename="') and disp.endswith('.pdf"')

    # Creator2 cannot discard Creator1's draft -> 403
    assert client.delete(f"/api/pos/{po_id}", headers=c2).status_code == 403

    # Submit -> Creator1 cannot discard a SUBMITTED PO -> 409
    assert client.post(f"/api/pos/{po_id}/submit", headers=c1).status_code == 200
    assert client.delete(f"/api/pos/{po_id}", headers=c1).status_code == 409

    # Reject -> Creator1 cannot discard a REJECTED PO -> 409
    assert client.post(f"/api/pos/{po_id}/reject", headers=a1, json={"reason": "Fix price"}).status_code == 200
    assert client.delete(f"/api/pos/{po_id}", headers=c1).status_code == 409

    # Fresh DRAFT can be discarded by owner -> 200, then 404
    r_draft = client.post(
        "/api/pos",
        headers=c1,
        json={"po_number": "PO-TEMP-DEL", "po_date": "15-11-2026", "vendor_name": "Temp", "document_total": "100", "line_items": []},
    )
    draft_id = r_draft.json()["id"]
    assert client.delete(f"/api/pos/{draft_id}", headers=c1).status_code == 200
    assert client.get(f"/api/pos/{draft_id}", headers=c1).status_code == 404


def test_expired_jwt_submit_ownership_and_storage_failure(monkeypatch):
    from app.storage import StorageError, storage_client

    c1 = login_headers("creator1", "Creator1@2026")
    c2 = login_headers("creator2", "Creator2@2026")

    # Tampered JWT -> 401
    assert client.get("/api/pos", headers={"Authorization": "Bearer invalid.jwt.token"}).status_code == 401

    # Creator2 cannot submit Creator1's draft -> 403
    r = client.post(
        "/api/pos",
        headers=c1,
        json={
            "po_number": "PO-2026-777",
            "po_date": "15-11-2026",
            "vendor_name": "V1",
            "document_total": "100",
            "line_items": [{"sku": "S", "description": "D", "quantity": 1, "unit_price": "100", "line_total": "100"}],
        },
    )
    po_id = r.json()["id"]
    assert client.post(f"/api/pos/{po_id}/submit", headers=c2).status_code == 403

    # Storage failure on upload -> friendly 502 error without stack trace
    def fail_upload(*args, **kwargs):
        raise StorageError("Object storage down")

    monkeypatch.setattr(storage_client, "upload_pdf", fail_upload)
    with open(SAMPLES_DIR / "sample_1_digital.pdf", "rb") as f:
        r_fail = client.post("/api/pos/upload", headers=c1, files={"file": ("s1.pdf", f, "application/pdf")})
    assert r_fail.status_code == 502
    assert "Traceback" not in r_fail.text

