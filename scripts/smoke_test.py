"""End-to-end check of a RUNNING backend (uses only the Python standard library).

  python scripts/smoke_test.py                 # core B2B flow + scraping safety
  python scripts/smoke_test.py --dealers       # also runs the real dealer discovery (uses ~2 search credits)
  python scripts/smoke_test.py --base http://127.0.0.1:8001/api/v1

It creates throw-away demo companies in the database the server is using.
"""
import argparse
import json
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

results = []


def call(method, url, token=None, body=None, form=None, timeout=120):
    headers, data = {}, None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = r.read().decode()
            return r.status, (json.loads(text) if text[:1] in "{[" else text)
    except urllib.error.HTTPError as e:
        text = e.read().decode()
        try:
            return e.code, json.loads(text)
        except ValueError:
            return e.code, text
    except urllib.error.URLError as e:
        sys.exit(f"Cannot reach the server ({e.reason}). Start it first: uvicorn app.main:app --port 8001")


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS  " if ok else "FAIL  ") + name + (f"   ({detail})" if detail and not ok else ""))


def skip(name, why):
    print(f"SKIP  {name}   ({why})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8001/api/v1")
    ap.add_argument("--dealers", action="store_true", help="run the real dealer discovery too")
    args = ap.parse_args()
    base = args.base.rstrip("/")
    root = base.split("/api/")[0]
    n = random.randint(10000, 99999)

    st, body = call("GET", root + "/health")
    check("Server is alive (/health)", st == 200 and body.get("status") == "ok", body)

    def register(name, kind, email):
        st1, _ = call("POST", f"{base}/auth/register", body={"company_name": name, "company_type": kind,
                      "email": email, "password": "Password123", "full_name": "Demo"})
        st2, tok = call("POST", f"{base}/auth/login", form={"username": email, "password": "Password123"})
        return (st1 == 201 and st2 == 200), (tok.get("access_token") if isinstance(tok, dict) else None)

    ok1, seller = register("Acme Steel", "seller", f"seller{n}@demo.com")
    ok2, buyer = register("BuildCo", "buyer", f"buyer{n}@demo.com")
    ok3, other = register("Other Ltd", "buyer", f"other{n}@demo.com")
    check("Companies register and log in (JWT)", ok1 and ok2 and ok3)
    if not (ok1 and ok2 and ok3):
        sys.exit("Cannot continue without logins.")

    st, me = call("GET", f"{base}/auth/me", buyer)
    check("Token identifies the user and company", st == 200 and me.get("role") == "owner" and me.get("company_id"))

    st, p = call("POST", f"{base}/products", seller, {"sku": f"BOLT-{n}", "name": "Steel Bolt M10", "moq": 10,
                 "base_price": "10.00", "stock": 1000,
                 "tiers": [{"min_qty": 100, "unit_price": "8.50"}, {"min_qty": 500, "unit_price": "7.00"}]})
    check("Seller lists a product with MOQ and bulk pricing", st == 201, p)
    pid = p["id"]

    st, price = call("GET", f"{base}/products/{pid}/price?quantity=150")
    check("Bulk price: 150 units -> 8.50 each, total 1275.00",
          st == 200 and price["unit_price"] == "8.50" and price["total"] == "1275.00", price)

    st, _ = call("POST", f"{base}/products", buyer, {"sku": "X", "name": "X", "base_price": "1.00"})
    check("Role rule: a buyer cannot list products (403)", st == 403)

    addr = "1 Main St, Delhi"
    st, _ = call("POST", f"{base}/orders", buyer, {"items": [{"product_id": pid, "quantity": 5}], "shipping_address": addr})
    check("Minimum order rule: 5 units rejected (400)", st == 400)

    st, o = call("POST", f"{base}/orders", buyer, {"items": [{"product_id": pid, "quantity": 200}],
                 "shipping_address": addr, "po_number": "PO-1"})
    check("Order of 200 units: total 1700.00, status pending", st == 201 and o["total"] == "1700.00" and o["status"] == "pending", o)
    st, prod = call("GET", f"{base}/products/{pid}")
    check("Stock is reserved (1000 -> 800)", prod["stock"] == 800, prod)

    st, _ = call("GET", f"{base}/orders/{o['id']}", other)
    check("Privacy: another company cannot see the order (404)", st == 404)

    st, _ = call("PATCH", f"{base}/orders/{o['id']}/status", seller, {"status": "delivered"})
    check("Status flow: pending -> delivered is refused (409)", st == 409)
    flow_ok = all(call("PATCH", f"{base}/orders/{o['id']}/status", seller, {"status": s})[0] == 200
                  for s in ("confirmed", "shipped", "delivered"))
    check("Status flow: confirmed -> shipped -> delivered works", flow_ok)

    st, o2 = call("POST", f"{base}/orders", buyer, {"items": [{"product_id": pid, "quantity": 100}], "shipping_address": addr})
    call("PATCH", f"{base}/orders/{o2['id']}/status", buyer, {"status": "cancelled"})
    st, prod = call("GET", f"{base}/products/{pid}")
    check("Cancelling an order puts the stock back (800)", prod["stock"] == 800, prod)

    st, r = call("POST", f"{base}/rfqs", buyer, {"product_id": pid, "quantity": 600, "target_price": "6.00"})
    valid = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 7 * 86400))
    st, q = call("POST", f"{base}/rfqs/{r['id']}/quotes", seller, {"unit_price": "6.50", "valid_until": valid})
    st, o3 = call("POST", f"{base}/quotes/{q['id']}/accept", buyer, {"shipping_address": addr})
    check("Request for quote -> quote -> order at 6.50, total 3900.00",
          st == 201 and o3["total"] == "3900.00" and o3["quote_id"] == q["id"], o3)

    st, s = call("POST", f"{base}/seller-scrape", buyer, {"url": "https://example.com"})
    if st == 201:
        check("Scrape a real website (example.com)", s["status"] == "done" and s["data"]["name"] == "Example Domain", s)
    else:
        skip("Scrape a real website", f"HTTP {st}: {s.get('detail') if isinstance(s, dict) else s}")

    for bad in ("http://127.0.0.1/", "http://169.254.169.254/latest/meta-data/"):
        st, e = call("POST", f"{base}/seller-scrape", buyer, {"url": bad})
        check(f"Safety (SSRF): {bad} is blocked", st == 400 and "not allowed" in json.dumps(e), e)

    if args.dealers:
        print("\nRunning real dealer discovery (can take up to a minute)...")
        st, job = call("POST", f"{base}/dealer-discovery", buyer, {"url": "https://example.com",
                       "category": "air conditioner", "location": "Pune", "max_dealers": 8})
        if st != 202:
            check("Dealer discovery starts", False, job)
        else:
            jid, status = job["id"], "queued"
            for _ in range(90):
                time.sleep(2)
                st, j = call("GET", f"{base}/dealer-discovery/{jid}", buyer)
                status = j["status"]
                if status in ("done", "failed"):
                    break
            check("Dealer discovery finishes", status == "done", j.get("error") if isinstance(j, dict) else j)
            if status == "done":
                st, leads = call("GET", f"{base}/dealer-leads?job_id={jid}", buyer)
                print(f"      Dealers saved: {len(leads)}")
                for l in leads:
                    print(f"      - {l['name'][:45]} | {l['domain']} | emails: {', '.join(l['emails']) or '-'}"
                          f" | phones: {', '.join(l['phones']) or '-'} | score {l['score']}")
                if leads:
                    st, upd = call("PATCH", f"{base}/dealer-leads/{leads[0]['id']}", buyer, {"status": "contacted"})
                    check("A lead can be marked 'contacted'", st == 200 and upd["status"] == "contacted")
                    st, csv_text = call("GET", f"{base}/dealer-leads/export.csv?job_id={jid}", buyer)
                    check("Leads export as CSV", st == 200 and csv_text.startswith("name,website"))
                else:
                    print("      (0 dealers had a readable email/phone this time. Try another city or max_dealers 20.)")

    passed, total = sum(results), len(results)
    print(f"\n{passed}/{total} checks passed")
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
