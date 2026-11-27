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

