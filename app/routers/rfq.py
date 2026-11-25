from datetime import timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_company, get_current_user, require_buyer, require_seller
from ..models import (
    RFQ,
    Company,
    Order,
    Product,
    Quote,
    QuoteStatus,
    RFQStatus,
    User,
    utcnow,
)
from ..schemas import OrderOut, QuoteAccept, QuoteCreate, QuoteOut, RFQCreate, RFQOut
from ..services import place_order

router = APIRouter(tags=["RFQ & Quotes"])


def _naive_utc(dt):
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def _get_visible_rfq(db: Session, rfq_id: int, company: Company) -> RFQ:
    rfq = db.get(RFQ, rfq_id)
    if not rfq or company.id not in (rfq.buyer_company_id, rfq.seller_company_id):
        raise HTTPException(404, "RFQ not found")
    return rfq


@router.post("/rfqs", response_model=RFQOut, status_code=status.HTTP_201_CREATED)
def create_rfq(
    data: RFQCreate,
    user: User = Depends(get_current_user),
    buyer: Company = Depends(require_buyer),
    db: Session = Depends(get_db),
):
    product = db.get(Product, data.product_id)
    if not product or not product.is_active:
        raise HTTPException(404, "Product not found")
    if product.seller_id == buyer.id:
        raise HTTPException(400, "You cannot request a quote from your own company")
    rfq = RFQ(
        buyer_company_id=buyer.id,
        seller_company_id=product.seller_id,
        product_id=product.id,
        created_by=user.id,
        quantity=data.quantity,
        target_price=data.target_price,
        message=data.message,
    )
    db.add(rfq)
    db.commit()
    return rfq


@router.get("/rfqs", response_model=list[RFQOut])
def list_rfqs(
    status_: RFQStatus | None = None,
    company: Company = Depends(get_company),
    db: Session = Depends(get_db),
):
    """Buyers see RFQs they sent; sellers see RFQs addressed to them."""
    stmt = select(RFQ).where(
        (RFQ.buyer_company_id == company.id) | (RFQ.seller_company_id == company.id)
    )
    if status_:
        stmt = stmt.where(RFQ.status == status_)
    return db.scalars(stmt.order_by(RFQ.id.desc())).all()


@router.get("/rfqs/{rfq_id}", response_model=RFQOut)
def get_rfq(rfq_id: int, company: Company = Depends(get_company), db: Session = Depends(get_db)):
    return _get_visible_rfq(db, rfq_id, company)


@router.post("/rfqs/{rfq_id}/quotes", response_model=QuoteOut, status_code=status.HTTP_201_CREATED)
def submit_quote(
    rfq_id: int,
    data: QuoteCreate,
    seller: Company = Depends(require_seller),
    db: Session = Depends(get_db),
):
    rfq = db.get(RFQ, rfq_id)
    if not rfq or rfq.seller_company_id != seller.id:
        raise HTTPException(404, "RFQ not found")
    if rfq.status not in (RFQStatus.open, RFQStatus.quoted):
        raise HTTPException(409, f"RFQ is {rfq.status.value}")
    valid_until = _naive_utc(data.valid_until)
    if valid_until <= utcnow():
        raise HTTPException(400, "valid_until must be in the future")
    for old in rfq.quotes:  # a new quote supersedes pending ones
        if old.status == QuoteStatus.pending:
            old.status = QuoteStatus.rejected
    quote = Quote(rfq_id=rfq.id, unit_price=data.unit_price, valid_until=valid_until, note=data.note)
    rfq.status = RFQStatus.quoted
    db.add(quote)
    db.commit()
    return quote


def _get_buyer_quote(db: Session, quote_id: int, buyer: Company) -> tuple[Quote, RFQ]:
    quote = db.get(Quote, quote_id)
    rfq = db.get(RFQ, quote.rfq_id) if quote else None
    if not quote or rfq.buyer_company_id != buyer.id:
        raise HTTPException(404, "Quote not found")
    if quote.status != QuoteStatus.pending:
        raise HTTPException(409, f"Quote is already {quote.status.value}")
    return quote, rfq


@router.post("/quotes/{quote_id}/accept", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
def accept_quote(
    quote_id: int,
    data: QuoteAccept,
    user: User = Depends(get_current_user),
    buyer: Company = Depends(require_buyer),
    db: Session = Depends(get_db),
):
    """Accepting a quote creates the order at the quoted price."""
    quote, rfq = _get_buyer_quote(db, quote_id, buyer)
    if quote.valid_until <= utcnow():
        raise HTTPException(status.HTTP_410_GONE, "Quote has expired")
    product = db.get(Product, rfq.product_id)
    order = place_order(
        db,
        buyer_company_id=buyer.id,
        user_id=user.id,
        lines=[(product, rfq.quantity, quote.unit_price)],
        shipping_address=data.shipping_address,
        po_number=data.po_number,
        quote_id=quote.id,
    )
    quote.status = QuoteStatus.accepted
    rfq.status = RFQStatus.accepted
    db.commit()
    return order


@router.post("/quotes/{quote_id}/reject", response_model=QuoteOut)
def reject_quote(quote_id: int, buyer: Company = Depends(require_buyer), db: Session = Depends(get_db)):
    quote, rfq = _get_buyer_quote(db, quote_id, buyer)
    quote.status = QuoteStatus.rejected
    rfq.status = RFQStatus.open  # seller may re-quote
    db.commit()
    return quote
