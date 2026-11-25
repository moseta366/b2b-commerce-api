import os
import tempfile

# Use a throwaway database + admin so the test never touches your real b2b.db
_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(_tmp, "test.db").replace("\\", "/")
os.environ["FIRST_ADMIN_EMAIL"] = "admin@test.com"
os.environ["FIRST_ADMIN_PASSWORD"] = "AdminPass123"
os.environ["REQUIRE_SELLER_VERIFICATION"] = "false"

from datetime import datetime, timedelta, timezone  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

API = "/api/v1"


def register(c, name, ctype, email):
    r = c.post(f"{API}/auth/register", json={
        "company_name": name, "company_type": ctype, "email": email,
        "password": "Password123", "full_name": name + " Owner"})
    assert r.status_code == 201, r.text
    t = c.post(f"{API}/auth/login", data={"username": email, "password": "Password123"})
    assert t.status_code == 200, t.text
    return {"Authorization": f"Bearer {t.json()['access_token']}"}


def test_full_b2b_flow():
    with TestClient(app) as c:
        seller = register(c, "Acme Steel", "seller", "s@acme.com")
        buyer = register(c, "BuildCo", "buyer", "b@buildco.com")

        # buyers can't list products
        assert c.post(f"{API}/products", headers=buyer, json={
            "sku": "X", "name": "X", "base_price": "1.00"}).status_code == 403

        # seller lists product with volume tiers
        r = c.post(f"{API}/products", headers=seller, json={
            "sku": "BOLT-10", "name": "Steel Bolt M10", "unit": "box", "moq": 10,
            "base_price": "10.00", "stock": 1000,
            "tiers": [{"min_qty": 100, "unit_price": "8.50"}, {"min_qty": 500, "unit_price": "7.00"}]})
        assert r.status_code == 201, r.text
        pid = r.json()["id"]

        # tier pricing
        p = c.get(f"{API}/products/{pid}/price", params={"quantity": 150}).json()
        assert p["unit_price"] == "8.50" and p["total"] == "1275.00"

        # MOQ enforced
        r = c.post(f"{API}/orders", headers=buyer, json={
            "items": [{"product_id": pid, "quantity": 5}], "shipping_address": "1 Main St, Delhi"})
        assert r.status_code == 400

        # direct order, tier price applied, stock reserved
        r = c.post(f"{API}/orders", headers=buyer, json={
            "items": [{"product_id": pid, "quantity": 200}], "shipping_address": "1 Main St, Delhi",
            "po_number": "PO-1"})
        assert r.status_code == 201, r.text
        order = r.json()
        assert order["total"] == "1700.00"
        assert c.get(f"{API}/products/{pid}").json()["stock"] == 800

        # seller workflow + illegal transition
        oid = order["id"]
        assert c.patch(f"{API}/orders/{oid}/status", headers=seller, json={"status": "shipped"}).status_code == 409
        for st in ("confirmed", "shipped", "delivered"):
            assert c.patch(f"{API}/orders/{oid}/status", headers=seller, json={"status": st}).status_code == 200

        # buyer cancel restores stock
        o2 = c.post(f"{API}/orders", headers=buyer, json={
            "items": [{"product_id": pid, "quantity": 100}], "shipping_address": "1 Main St, Delhi"}).json()
        assert c.get(f"{API}/products/{pid}").json()["stock"] == 700
        assert c.patch(f"{API}/orders/{o2['id']}/status", headers=buyer, json={"status": "cancelled"}).status_code == 200
        assert c.get(f"{API}/products/{pid}").json()["stock"] == 800

        # RFQ -> quote -> accept -> order
        rfq = c.post(f"{API}/rfqs", headers=buyer, json={
            "product_id": pid, "quantity": 600, "target_price": "6.00", "message": "Bulk deal?"}).json()
        valid = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
        q = c.post(f"{API}/rfqs/{rfq['id']}/quotes", headers=seller, json={
            "unit_price": "6.50", "valid_until": valid})
        assert q.status_code == 201, q.text
        acc = c.post(f"{API}/quotes/{q.json()['id']}/accept", headers=buyer, json={
            "shipping_address": "1 Main St, Delhi"})
        assert acc.status_code == 201, acc.text
        assert acc.json()["total"] == "3900.00" and acc.json()["quote_id"] == q.json()["id"]
        assert c.get(f"{API}/rfqs/{rfq['id']}", headers=seller).json()["status"] == "accepted"

        # tenant isolation: a third company can't see these
        other = register(c, "Other Ltd", "buyer", "o@other.com")
        assert c.get(f"{API}/orders/{oid}", headers=other).status_code == 404
        assert c.get(f"{API}/orders", headers=other).json() == []

        # admin access
        adm = c.post(f"{API}/auth/login", data={"username": "admin@test.com", "password": "AdminPass123"})
        ah = {"Authorization": f"Bearer {adm.json()['access_token']}"}
        assert len(c.get(f"{API}/admin/companies", headers=ah).json()) == 3
        assert c.get(f"{API}/admin/companies", headers=buyer).status_code == 403
