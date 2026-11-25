# B2B Commerce API (FastAPI)

Multi-tenant B2B backend: companies, team users, catalog with MOQ + volume pricing,
RFQ -> quote -> order flow, and an order lifecycle with stock reservation.

## Run (Windows PowerShell)
    python -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    uvicorn app.main:app --reload

Docs: http://127.0.0.1:8000/docs  |  Tests: pytest

## Settings (.env)
DATABASE_URL, SECRET_KEY, ACCESS_TOKEN_EXPIRE_MINUTES,
REQUIRE_SELLER_VERIFICATION, FIRST_ADMIN_EMAIL, FIRST_ADMIN_PASSWORD
