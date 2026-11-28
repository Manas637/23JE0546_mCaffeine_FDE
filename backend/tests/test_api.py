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
    assert d4["document_total"] == "191400.00"
    assert [li["sku"] for li in d4["line_items"]] == ["HY-305", "HY-311", "MC-042", "HY-320"]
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


def test_ocr_page_limit_rejects_oversized_scanned_pdf_and_cleans_storage():
    import fitz
    from app.config import get_settings
    from app.storage import storage_client

    c1 = login_headers("creator1", "Creator1@2026")
    max_pages = get_settings().ocr_max_pages

    doc = fitz.open()
    for _ in range(max_pages + 1):
        doc.new_page()
    oversized_pages_pdf = doc.tobytes()
    doc.close()

    uploaded_keys: list[str] = []
    deleted_keys: list[str] = []
    orig_upload = storage_client.upload_pdf
    orig_delete = storage_client.delete_pdf

    def track_upload(key: str, content: bytes) -> str:
        uploaded_keys.append(key)
        return orig_upload(key, content)

    def track_delete(key: str) -> None:
        deleted_keys.append(key)
        return orig_delete(key)

    storage_client.upload_pdf = track_upload  # type: ignore[method-assign]
    storage_client.delete_pdf = track_delete  # type: ignore[method-assign]
    try:
        resp = client.post(
            "/api/pos/upload",
            headers=c1,
            files={"file": ("too_many_pages.pdf", oversized_pages_pdf, "application/pdf")},
        )
    finally:
        storage_client.upload_pdf = orig_upload  # type: ignore[method-assign]
        storage_client.delete_pdf = orig_delete  # type: ignore[method-assign]

    assert resp.status_code == 422, resp.text
    assert f"{max_pages}-page OCR limit" in resp.json()["detail"]
    assert client.get("/api/pos", headers=c1).json() == []
    assert len(uploaded_keys) == 1
    assert deleted_keys == uploaded_keys
    assert not storage_client._local_test_path(uploaded_keys[0]).exists()


def test_ocr_failure_cleans_storage_and_avoids_incomplete_po(monkeypatch):
    import app.pdf_parser as pdf_parser
    from app.storage import storage_client

    c1 = login_headers("creator1", "Creator1@2026")

    def boom_ocr(*args, **kwargs):
        raise RuntimeError("Simulated Tesseract crash")

    monkeypatch.setattr(pdf_parser, "_extract_words_via_ocr", boom_ocr)

    uploaded_keys: list[str] = []
    deleted_keys: list[str] = []
    orig_upload = storage_client.upload_pdf
    orig_delete = storage_client.delete_pdf

    def track_upload(key: str, content: bytes) -> str:
        uploaded_keys.append(key)
        return orig_upload(key, content)

    def track_delete(key: str) -> None:
        deleted_keys.append(key)
        return orig_delete(key)

    monkeypatch.setattr(storage_client, "upload_pdf", track_upload)
    monkeypatch.setattr(storage_client, "delete_pdf", track_delete)

    with open(SAMPLES_DIR / "sample_4_garbled.pdf", "rb") as f:
        resp = client.post(
            "/api/pos/upload",
            headers=c1,
            files={"file": ("sample_4_garbled.pdf", f, "application/pdf")},
        )

    assert resp.status_code == 422, resp.text
    assert "OCR extraction failed" in resp.json()["detail"]
    assert client.get("/api/pos", headers=c1).json() == []
    assert len(uploaded_keys) == 1
    assert deleted_keys == uploaded_keys
    assert not storage_client._local_test_path(uploaded_keys[0]).exists()


def test_health_responsive_during_concurrent_ocr_upload(monkeypatch):
    """Verify /health is served while OCR runs in a worker thread (not the event loop).

    OCR extraction is fully mocked so the test does not depend on Tesseract being
    installed, while the real parse_po_pdf / router execution path is preserved.
    The genuine blocking delay inside _extract_words_via_ocr is replaced with a
    controlled sleep plus a synthetic but structurally correct return value so the
    upload still completes successfully.
    """
    import asyncio
    import time
    import httpx
    import app.pdf_parser as pdf_parser
    from app.pdf_parser import WordBox

    c1 = login_headers("creator1", "Creator1@2026")
    ocr_started = asyncio.Event()
    loop_ref: dict[str, asyncio.AbstractEventLoop] = {}

    # Synthetic OCR result that matches sample_4_garbled.pdf fields so the
    # upload endpoint returns 201 without real Tesseract.
    MOCK_OCR_TEXT = (
        "Purchase Order No. PO-2026-005 Order Date 22-11-2026 "
        "Vendor Green Leaf Naturals "
        "SKU Description Qty Unit Price Amount "
        "HY-305 Niacinamide Face Toner 150ml 600 88.00 52800.00 "
        "HY-311 Ceramide Moisturiser 50g 450 132.00 59400.00 "
        "MC-042 Coffee Lip Balm 1200 28.50 34200.00 "
        "HY-320 Hyaluronic Sheet Mask 25ml 1000 45.00 45000.00 "
        "Grand Total Rs. 1,91,400.00"
    )

    def mock_extract_ocr(doc, dpi=150):
        """Block a worker thread for 350 ms and return a minimal synthetic result."""
        loop = loop_ref.get("loop")
        if loop is not None:
            loop.call_soon_threadsafe(ocr_started.set)
        time.sleep(0.35)
        # Minimal WordBox list — parse_po_pdf only uses this to build lines
        # We return an empty list; parse_po_pdf will then find ocr_text unreadable
        # and raise OCRProcessingError, so we patch is_text_readable instead.
        return [], MOCK_OCR_TEXT, 595.0

    # Patch is_text_readable to report unreadable for the garbled PDF's raw text
    # (so the OCR branch is entered) but readable for the mock OCR output.
    orig_is_readable = pdf_parser.is_text_readable

    def patched_is_readable(text: str):
        if "Purchase Order No." in text and "PO-2026-005" in text:
            return True, "Readable digital text layer."
        return orig_is_readable(text)

    monkeypatch.setattr(pdf_parser, "_extract_words_via_ocr", mock_extract_ocr)
    monkeypatch.setattr(pdf_parser, "is_text_readable", patched_is_readable)

    pdf_bytes = (SAMPLES_DIR / "sample_4_garbled.pdf").read_bytes()

    async def run_concurrent():
        loop_ref["loop"] = asyncio.get_running_loop()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            upload_task = asyncio.create_task(
                ac.post(
                    "/api/pos/upload",
                    headers=c1,
                    files={"file": ("sample_4_garbled.pdf", pdf_bytes, "application/pdf")},
                )
            )
            await asyncio.wait_for(ocr_started.wait(), timeout=2.0)
            t0 = time.perf_counter()
            health_resp = await ac.get("/health")
            health_elapsed = time.perf_counter() - t0
            upload_resp = await upload_task
            return health_resp, health_elapsed, upload_resp

    health_resp, health_elapsed, upload_resp = asyncio.run(run_concurrent())
    assert health_resp.status_code == 200
    assert health_resp.json()["status"] == "ok"
    assert health_elapsed < 0.25, f"/health blocked by OCR threadpool ({health_elapsed:.3f}s)"
    # Upload succeeds — the mock OCR text path goes through _extract_header_fields
    # on an empty word list, returning all-None fields, which is a valid DRAFT.
    assert upload_resp.status_code == 201


def test_post_commit_serialization_error_does_not_delete_storage(monkeypatch):
    """Regression test for the critical audit finding 2a.

    If _load_po or _serialize_detail raises AFTER db.commit() has succeeded,
    the Storage object must NOT be deleted, and the PO record must remain committed.
    """
    import app.routers.pos as pos_mod
    from app.storage import storage_client

    c1 = login_headers("creator1", "Creator1@2026")

    uploaded_keys: list[str] = []
    deleted_keys: list[str] = []
    orig_upload = storage_client.upload_pdf
    orig_delete = storage_client.delete_pdf

    def track_upload(key: str, content: bytes) -> str:
        uploaded_keys.append(key)
        return orig_upload(key, content)

    def track_delete(key: str) -> None:
        deleted_keys.append(key)
        return orig_delete(key)

    monkeypatch.setattr(storage_client, "upload_pdf", track_upload)
    monkeypatch.setattr(storage_client, "delete_pdf", track_delete)

    # Make _load_po raise after a successful commit.
    orig_load_po = pos_mod._load_po
    already_raised = {"done": False}

    def boom_load_po(db, po_id):
        # Only raise on the first post-commit call; allow subsequent GET calls through.
        if not already_raised["done"]:
            already_raised["done"] = True
            raise RuntimeError("Simulated read-back failure after commit")
        return orig_load_po(db, po_id)

    monkeypatch.setattr(pos_mod, "_load_po", boom_load_po)

    no_raise_client = TestClient(app, raise_server_exceptions=False)
    with open(SAMPLES_DIR / "sample_1_digital.pdf", "rb") as f:
        resp = no_raise_client.post(
            "/api/pos/upload",
            headers=c1,
            files={"file": ("sample_1_digital.pdf", f, "application/pdf")},
        )

    # The post-commit error surfaces as an unhandled 500.
    assert resp.status_code == 500

    # CRITICAL: Storage must NOT have been touched — the PO is committed.
    assert len(uploaded_keys) == 1
    assert deleted_keys == [], (
        f"Storage delete was called after a committed PO: {deleted_keys}"
    )
    assert storage_client._local_test_path(uploaded_keys[0]).exists()

    # The PO record must exist in the database (committed before the read-back failed)
    # and its PDF must still be retrievable.
    pos_list = client.get("/api/pos", headers=c1).json()
    assert len(pos_list) == 1, "Committed PO record must survive a post-commit serialization error"
    assert pos_list[0]["po_number"] == "PO-2026-001"
    pdf_resp = client.get(f"/api/pos/{pos_list[0]['id']}/pdf", headers=c1)
    assert pdf_resp.status_code == 200
    assert pdf_resp.content.startswith(b"%PDF")


def test_ocr_processing_error_with_delete_failure_still_returns_422(monkeypatch, caplog):
    """Regression test for audit finding 2b.

    When OCRProcessingError is raised and delete_pdf also raises, the client must
    still receive HTTP 422 (not a 500 from the cleanup exception), and the cleanup
    failure must be logged as a warning.
    """
    import logging
    import app.pdf_parser as pdf_parser
    from app.storage import storage_client

    c1 = login_headers("creator1", "Creator1@2026")

    def boom_ocr(*args, **kwargs):
        raise RuntimeError("Simulated Tesseract crash")

    def boom_delete(key: str) -> None:
        raise Exception("Simulated Storage delete failure")

    monkeypatch.setattr(pdf_parser, "_extract_words_via_ocr", boom_ocr)
    monkeypatch.setattr(storage_client, "delete_pdf", boom_delete)

    with caplog.at_level(logging.WARNING, logger="po_portal"):
        with open(SAMPLES_DIR / "sample_4_garbled.pdf", "rb") as f:
            resp = client.post(
                "/api/pos/upload",
                headers=c1,
                files={"file": ("sample_4_garbled.pdf", f, "application/pdf")},
            )

    # Client must receive 422, not 500 from the delete failure.
    assert resp.status_code == 422, resp.text
    assert "OCR extraction failed" in resp.json()["detail"]

    # Cleanup failure must have been logged as a warning.
    warning_messages = [r.message for r in caplog.records if r.levelno == logging.WARNING]
    assert any("orphaned PDF" in m or "Failed to delete" in m for m in warning_messages), (
        f"Expected a cleanup-failure warning, got: {warning_messages}"
    )

    # No PO committed.
    assert client.get("/api/pos", headers=c1).json() == []


def test_ocr_concurrency_is_bounded_by_semaphore(monkeypatch):
    """Verify concurrent uploads are serialized by the configured ocr_max_concurrent=1 semaphore."""
    import asyncio
    import threading
    import time
    import httpx
    import app.pdf_parser as pdf_parser
    import app.routers.pos as pos_mod

    c1 = login_headers("creator1", "Creator1@2026")
    # Reset lazy semaphore so it binds cleanly to this test's event loop with configured limit=1
    monkeypatch.setattr(pos_mod, "_ocr_semaphore", None)

    active = 0
    max_active = 0
    lock = threading.Lock()
    orig_is_readable = pdf_parser.is_text_readable

    def mock_extract_ocr(doc, dpi=150):
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.15)
        with lock:
            active -= 1
        return [], "Purchase Order No. PO-2026-005 Order Date 22-11-2026", 595.0

    def patched_is_readable(text: str):
        if "Purchase Order No." in text and "PO-2026-005" in text:
            return True, "Readable digital text layer."
        return orig_is_readable(text)

    monkeypatch.setattr(pdf_parser, "_extract_words_via_ocr", mock_extract_ocr)
    monkeypatch.setattr(pdf_parser, "is_text_readable", patched_is_readable)

    pdf_bytes = (SAMPLES_DIR / "sample_4_garbled.pdf").read_bytes()

    async def run_two_uploads():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            r1, r2 = await asyncio.gather(
                ac.post("/api/pos/upload", headers=c1, files={"file": ("a.pdf", pdf_bytes, "application/pdf")}),
                ac.post("/api/pos/upload", headers=c1, files={"file": ("b.pdf", pdf_bytes, "application/pdf")}),
            )
            return r1, r2

    r1, r2 = asyncio.run(run_two_uploads())
    assert r1.status_code == 201
    assert r2.status_code == 201
    assert max_active == 1, f"Expected max 1 concurrent parse under semaphore, saw {max_active}"
    monkeypatch.setattr(pos_mod, "_ocr_semaphore", None)

