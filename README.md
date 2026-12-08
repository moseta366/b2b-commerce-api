# B2B Commerce API

A multi-tenant B2B commerce backend built with **FastAPI**, **SQLAlchemy**, and **PostgreSQL/SQLite**. It provides company-based accounts, product catalog management, volume-based pricing, request-for-quotation (RFQ) workflows, order processing, seller website data extraction, and dealer-discovery building blocks.

> **Project status:** Core API routes are mounted under `/api/v1`. The repository also contains dealer-discovery schemas and pipeline code; the discovery module is not currently exposed as an HTTP router by `app/main.py`.

## Features

- **Multi-tenant company accounts:** Register buyer, seller, or combined buyer/seller companies.
- **Authentication and roles:** JWT bearer tokens, password hashing, owner/member/admin roles, and company-level access checks.
- **Team management:** Company owners can create and list team members.
- **Product catalog:** Categories, seller-managed products, SKU uniqueness per seller, stock, minimum order quantity (MOQ), and volume-price tiers.
- **RFQ and quotations:** Buyers request quotes; sellers submit time-limited quotes; buyers accept or reject them.
- **Order management:** Direct orders and quote-based orders, stock reservation, and controlled order-status transitions.
- **Seller website extraction:** Extract publicly available company details, email addresses, phone numbers, GSTINs, social links, addresses, and structured product information. Results are stored as unverified records for review.
- **Dealer-discovery building blocks:** Tavily search integration, website scraping, lead scoring, and dealer-lead persistence models.
- **Interactive API documentation:** Swagger UI and ReDoc.
- **Container support:** Docker image and Docker Compose setup with PostgreSQL 16.

## Technology Stack

| Component | Technology |
|---|---|
| API framework | FastAPI |
| Runtime | Python 3.12 (Docker image) |
| ORM | SQLAlchemy 2.x |
| Database | PostgreSQL 16 / SQLite |
| Validation and settings | Pydantic v2, pydantic-settings |
| Authentication | PyJWT, bcrypt |
| HTTP and scraping | httpx, Beautiful Soup 4 |
| Web search | Tavily (optional) |
| ASGI server | Uvicorn |
| Testing | pytest |
| Containerization | Docker, Docker Compose |

## Project Structure

```text
b2b-commerce-api/
├── app/
│   ├── main.py          # FastAPI application and router registration
│   ├── config.py        # Environment-based settings
│   ├── database.py      # SQLAlchemy engine and sessions
│   ├── deps.py          # Authentication and role/company dependencies
│   ├── models.py        # Database models
│   ├── schemas.py       # Pydantic request/response schemas
│   ├── security.py      # Password hashing and JWT helpers
│   ├── services.py      # Pricing and order business logic
│   ├── scraper.py       # Seller website scraping and extraction
│   ├── search.py        # Tavily search client
│   ├── discovery.py     # Dealer-discovery pipeline
│   └── routers/
│       ├── auth.py
│       ├── companies.py
│       ├── products.py
│       ├── rfq.py
│       ├── orders.py
│       └── scrape.py
├── tests/
│   ├── test_flow.py
│   └── test_scraper.py
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── README.md
```

## Getting Started

### Requirements

- Python 3.12 recommended (the Docker image uses Python 3.12)
- pip and Git
- PostgreSQL 16 for a persistent PostgreSQL setup, or SQLite for local development
- Docker Engine/Desktop and Docker Compose (optional)

### 1. Clone the repository

```bash
git clone https://github.com/moseta366/b2b-commerce-api.git
cd b2b-commerce-api
```

### 2. Create and activate a virtual environment

**Windows PowerShell**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

**Linux / macOS**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install dependencies

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 4. Configure environment variables

Create a `.env` file in the project root:

```env
APP_NAME=B2B Commerce API

# Local development database
DATABASE_URL=sqlite:///./b2b.db

# Replace with a long, random secret before deployment
SECRET_KEY=replace-this-with-a-long-random-secret
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=60

# Optional seller verification requirement
REQUIRE_SELLER_VERIFICATION=false

# Optional initial platform administrator
FIRST_ADMIN_EMAIL=admin@example.com
FIRST_ADMIN_PASSWORD=replace-with-a-strong-password

# Allowed frontend origins (JSON array)
CORS_ORIGINS=["http://localhost:3000"]

# Optional Tavily key for dealer-discovery search
TAVILY_API_KEY=

# Per-company request limits
SCRAPE_HOURLY_LIMIT=10
DISCOVERY_DAILY_LIMIT=15
```

The `.env` file is optional for local SQLite development because the application defines defaults in `app/config.py`. The initial platform administrator is created only when both `FIRST_ADMIN_EMAIL` and `FIRST_ADMIN_PASSWORD` are provided and the email does not already exist.

**Security:** Never commit real credentials or production secrets. Use a unique, high-entropy `SECRET_KEY` and strong administrator credentials in deployed environments. Keep `.env` out of version control.

### 5. Run the API

```bash
uvicorn app.main:app --reload
```

The development server is available at:

- API base: http://127.0.0.1:8000
- Swagger UI: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc
- Health check: http://127.0.0.1:8000/health

The application creates database tables on startup using SQLAlchemy metadata. The source recommends using database migrations (for example, Alembic) for production schema changes.

## Run with Docker Compose

The included Compose file starts PostgreSQL 16 and the API.

1. Create a root-level `.env` file. At minimum, set a production-appropriate `SECRET_KEY`; set the initial admin credentials if you need a platform admin.

```env
SECRET_KEY=replace-this-with-a-long-random-secret
FIRST_ADMIN_EMAIL=admin@example.com
FIRST_ADMIN_PASSWORD=replace-with-a-strong-password
```

2. Build and start the services:

```bash
docker compose up --build
```

3. Open http://localhost:8000/docs.

Stop the services:

```bash
docker compose down
```

To also remove the PostgreSQL volume and permanently delete its local database data:

```bash
docker compose down -v
```

The Compose configuration supplies the API with a PostgreSQL connection string and waits for the database health check before starting the API. PostgreSQL data is stored in a named volume.

## API Overview

All business routers are mounted below **`/api/v1`**. The health endpoint is `/health`, outside that prefix.

| Area | Method | Endpoint | Description |
|---|---|---|---|
| Authentication | POST | `/api/v1/auth/register` | Register a company and its first owner |
| Authentication | POST | `/api/v1/auth/login` | Obtain a bearer access token |
| Authentication | GET | `/api/v1/auth/me` | Get the current user |
| Team | POST | `/api/v1/auth/team` | Add a company team member (owner only) |
| Team | GET | `/api/v1/auth/team` | List company team members (owner only) |
| Company | GET | `/api/v1/companies/me` | Get the current user's company |
| Admin | GET | `/api/v1/admin/companies` | List companies (admin only) |
| Admin | POST | `/api/v1/admin/companies/{company_id}/verify` | Verify or unverify a company |
| Catalog | GET | `/api/v1/categories` | List categories |
| Catalog | POST | `/api/v1/categories` | Create a category (admin only) |
| Products | GET | `/api/v1/products` | Search/list active products |
| Products | GET | `/api/v1/products/{product_id}` | Get a product |
| Products | GET | `/api/v1/products/{product_id}/price?quantity=100` | Calculate quantity-based pricing |
| Products | POST | `/api/v1/products` | Create a product (seller company) |
| Products | PATCH | `/api/v1/products/{product_id}` | Update own product |
| Products | DELETE | `/api/v1/products/{product_id}` | Deactivate own product |
| RFQ | POST | `/api/v1/rfqs` | Create a request for quotation |
| RFQ | GET | `/api/v1/rfqs` | List RFQs visible to the company |
| RFQ | GET | `/api/v1/rfqs/{rfq_id}` | Get an RFQ |
| Quotes | POST | `/api/v1/rfqs/{rfq_id}/quotes` | Submit a seller quote |
| Quotes | POST | `/api/v1/quotes/{quote_id}/accept` | Accept quote and create an order |
| Quotes | POST | `/api/v1/quotes/{quote_id}/reject` | Reject a quote |
| Orders | POST | `/api/v1/orders` | Create a direct order |
| Orders | GET | `/api/v1/orders` | List visible orders |
| Orders | GET | `/api/v1/orders/{order_id}` | Get an order |
| Orders | PATCH | `/api/v1/orders/{order_id}/status` | Update order status within allowed transitions |
| Seller scraping | POST | `/api/v1/seller-scrape` | Extract public business details from a website |
| Seller scraping | GET | `/api/v1/seller-scrape` | List stored scrape results |
| Seller scraping | GET | `/api/v1/seller-scrape/{scrape_id}` | Get one scrape result |

Use the interactive Swagger documentation at `/docs` for request bodies, parameters, filters, and response schemas.

## Typical B2B Workflow

1. A company registers as a buyer, seller, or both. The registering user becomes the company owner.
2. The owner signs in and receives a JWT bearer token.
3. A seller lists products with MOQ, stock, base price, and optional volume-price tiers.
4. A buyer browses products and calculates pricing for a requested quantity.
5. The buyer creates an RFQ for a seller's product.
6. The seller submits a quote with a unit price and expiry.
7. The buyer accepts the quote and provides shipping details; the API creates an order at the quoted price.
8. The order moves through permitted lifecycle states: `pending → confirmed → shipped → delivered`. Cancellation is allowed only for specific states and roles.

Direct orders are also supported. Order creation reserves stock; cancellation releases the reserved quantity.

## Authentication Example

The login endpoint uses OAuth2 password form fields. Send the registered email in the `username` field and the password in the `password` field.

```bash
curl -X POST "http://127.0.0.1:8000/api/v1/auth/login" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  --data-urlencode "username=buyer@example.com" \
  --data-urlencode "password=your-password"
```

Example response:

```json
{
  "access_token": "<access-token>",
  "token_type": "bearer"
}
```

Use the token on protected endpoints:

```bash
curl "http://127.0.0.1:8000/api/v1/auth/me" \
  -H "Authorization: Bearer <access-token>"
```

Swagger UI also supports bearer-token authorization for testing protected endpoints.

## Seller Website Scraping

The seller scraping endpoint accepts a website URL and stores extracted public business information for the authenticated user's company.

```bash
curl -X POST "http://127.0.0.1:8000/api/v1/seller-scrape" \
  -H "Authorization: Bearer <access-token>" \
  -H "Content-Type: application/json" \
  -d '{"url":"https://example.com"}'
```

Depending on the website content, the extracted profile may contain:

- Company/site name and description
- Website, logo, and address
- Public email addresses and phone numbers
- GSTINs found on the page
- Public social-media links
- Product details available in structured page metadata

Scrape history is scoped to the authenticated company. The default limit is **10 requests per company per hour** (`SCRAPE_HOURLY_LIMIT`). Extracted details are unverified and should be reviewed before being treated as accurate.

### Dealer-Discovery Module

The repository contains a dealer-discovery pipeline in `app/discovery.py`, plus schemas and database models for discovery jobs and dealer leads. The pipeline uses Tavily web search to find candidate dealer websites, scrapes those sites, scores potential leads, and stores public business contact details. It requires `TAVILY_API_KEY`.

**Integration note:** The current `app/main.py` does not register a dealer-discovery router. Treat this as an implementation module rather than an available REST endpoint until its router is added and included in the application.

## Database Configuration

The default local database is SQLite:

```env
DATABASE_URL=sqlite:///./b2b.db
```

For PostgreSQL, use a SQLAlchemy URL such as:

```env
DATABASE_URL=postgresql+psycopg://username:password@localhost:5432/database_name
```

Docker Compose configures the API to connect to its PostgreSQL 16 service automatically.

## Configuration Reference

| Variable | Default | Description |
|---|---|---|
| `APP_NAME` | `B2B Commerce API` | FastAPI application title |
| `DATABASE_URL` | `sqlite:///./b2b.db` | SQLAlchemy database connection URL |
| `SECRET_KEY` | Development-only value | JWT signing secret; replace for deployment |
| `ALGORITHM` | `HS256` | JWT signing algorithm |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `60` | Access-token lifetime |
| `REQUIRE_SELLER_VERIFICATION` | `false` | Require verified companies before product listing |
| `FIRST_ADMIN_EMAIL` | Unset | Optional initial platform-admin email |
| `FIRST_ADMIN_PASSWORD` | Unset | Optional initial platform-admin password |
| `CORS_ORIGINS` | `["*"]` | Allowed CORS origins |
| `SCRAPE_HOURLY_LIMIT` | `10` | Website scrape requests per company per hour |
| `TAVILY_API_KEY` | Unset | Tavily API key for dealer-discovery search |
| `DISCOVERY_DAILY_LIMIT` | `15` | Intended dealer-discovery jobs per company per day |

## Tests

Run the automated test suite from the repository root:

```bash
pytest
```

The repository includes tests for the commerce workflow and seller scraping behavior.

## Production Notes

Before deploying:

- Set a unique, high-entropy `SECRET_KEY` and strong administrator credentials.
- Restrict `CORS_ORIGINS` to the actual frontend origins.
- Use PostgreSQL or another supported production database rather than a local SQLite file.
- Use a migration tool such as Alembic instead of relying on `create_all()` for schema evolution.
- Configure backups, HTTPS, logging, monitoring, and database access controls.
- Review scraping permissions, applicable website terms, and privacy requirements. Process only publicly available business information for legitimate purposes.
- Do not treat scraped contact details or discovered leads as verified identities or guaranteed points of contact.

## License

No license file is currently included in this repository. Add a `LICENSE` file before distributing the project under an open-source license.
