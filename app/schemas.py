from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, HttpUrl

from .models import CompanyType, OrderStatus, QuoteStatus, RFQStatus, UserRole


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- Auth / companies / users ----------
class RegisterRequest(BaseModel):
    company_name: str = Field(min_length=2, max_length=200)
    company_type: CompanyType
    tax_id: str | None = None
    country: str | None = None
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)
    full_name: str = Field(min_length=1, max_length=150)


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class CompanyOut(ORM):
    id: int
    name: str
    type: CompanyType
    tax_id: str | None
    country: str | None
    verified: bool
    created_at: datetime


class UserOut(ORM):
    id: int
    email: EmailStr
    full_name: str
    role: UserRole
    company_id: int | None
    is_active: bool


class TeamMemberCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)
    full_name: str


# ---------- Catalog ----------
class CategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class CategoryOut(ORM):
    id: int
    name: str


class PriceTierIn(BaseModel):
    min_qty: int = Field(gt=0)
    unit_price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)


class PriceTierOut(ORM):
    min_qty: int
    unit_price: Decimal


class ProductCreate(BaseModel):
    sku: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    category_id: int | None = None
    unit: str = "pcs"
    moq: int = Field(default=1, gt=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    base_price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    stock: int = Field(default=0, ge=0)
    tiers: list[PriceTierIn] = []


class ProductUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    category_id: int | None = None
    unit: str | None = None
    moq: int | None = Field(default=None, gt=0)
    base_price: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    stock: int | None = Field(default=None, ge=0)
    is_active: bool | None = None
    tiers: list[PriceTierIn] | None = None  # if provided, replaces all tiers


class ProductOut(ORM):
    id: int
    seller_id: int
    category_id: int | None
    sku: str
    name: str
    description: str | None
    unit: str
    moq: int
    currency: str
    base_price: Decimal
    stock: int
    is_active: bool
    tiers: list[PriceTierOut]


class PriceQuoteOut(BaseModel):
    product_id: int
    quantity: int
    unit_price: Decimal
    total: Decimal
    currency: str


# ---------- RFQ / quotes ----------
class RFQCreate(BaseModel):
    product_id: int
    quantity: int = Field(gt=0)
    target_price: Decimal | None = Field(default=None, gt=0)
    message: str | None = None


class QuoteCreate(BaseModel):
    unit_price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    valid_until: datetime
    note: str | None = None


class QuoteOut(ORM):
    id: int
    rfq_id: int
    unit_price: Decimal
    valid_until: datetime
    note: str | None
    status: QuoteStatus
    created_at: datetime


class RFQOut(ORM):
    id: int
    buyer_company_id: int
    seller_company_id: int
    product_id: int
    quantity: int
    target_price: Decimal | None
    message: str | None
    status: RFQStatus
    created_at: datetime
    quotes: list[QuoteOut] = []


class QuoteAccept(BaseModel):
    shipping_address: str = Field(min_length=5)
    po_number: str | None = None


# ---------- Orders ----------
class OrderItemIn(BaseModel):
    product_id: int
    quantity: int = Field(gt=0)


class OrderCreate(BaseModel):
    items: list[OrderItemIn] = Field(min_length=1)
    shipping_address: str = Field(min_length=5)
    po_number: str | None = None


class OrderItemOut(ORM):
    product_id: int
    quantity: int
    unit_price: Decimal


class OrderOut(ORM):
    id: int
    buyer_company_id: int
    seller_company_id: int
    quote_id: int | None
    po_number: str | None
    shipping_address: str
    currency: str
    total: Decimal
    status: OrderStatus
    created_at: datetime
    items: list[OrderItemOut]


class OrderStatusUpdate(BaseModel):
    status: OrderStatus


# ---------- Seller data scraping ----------
class ScrapeRequest(BaseModel):
    url: HttpUrl


class ScrapedProfileOut(ORM):
    id: int
    url: str
    domain: str
    status: str
    data: dict
    created_at: datetime


# ---------- Dealer discovery ----------
class DiscoveryRequest(BaseModel):
    url: HttpUrl
    category: str | None = Field(default=None, max_length=80, description="e.g. 'air conditioner'. Optional, guessed from the site if empty")
    location: str | None = Field(default=None, max_length=100, description="City or state, e.g. 'Pune'")
    max_dealers: int = Field(default=10, ge=1, le=50)


class DiscoveryJobOut(ORM):
    id: int
    source_url: str
    category: str | None
    location: str | None
    max_dealers: int
    status: str
    found: int
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class DealerLeadOut(ORM):
    id: int
    job_id: int
    name: str
    website: str
    domain: str
    emails: list[str]
    phones: list[str]
    gstins: list[str]
    address: str
    score: int
    status: str
    source_query: str = ""
    created_at: datetime


class LeadStatusUpdate(BaseModel):
    status: Literal["new", "called", "interested", "not_interested", "not_reachable", "wrong_number", "contacted", "ignored"]
