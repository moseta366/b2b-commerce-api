from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from .models import Order, OrderItem, OrderStatus, Product

CENT = Decimal("0.01")


def unit_price_for(product: Product, qty: int) -> Decimal:
    """Base price, overridden by the highest volume tier the quantity qualifies for."""
    price = product.base_price
    for tier in sorted(product.tiers, key=lambda t: t.min_qty):
        if qty >= tier.min_qty:
            price = tier.unit_price
    return price


def place_order(
    db: Session,
    *,
    buyer_company_id: int,
    user_id: int,
    lines: list[tuple[Product, int, Decimal]],  # (product, qty, unit_price)
    shipping_address: str,
    po_number: str | None = None,
    quote_id: int | None = None,
) -> Order:
    """Validates a single-seller order, reserves stock, and persists it (caller commits)."""
    seller_ids = {p.seller_id for p, _, _ in lines}
    if len(seller_ids) != 1:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "An order must contain products from a single seller")
    seller_id = seller_ids.pop()
    if seller_id == buyer_company_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You cannot order from your own company")
    currencies = {p.currency for p, _, _ in lines}
    if len(currencies) != 1:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "All items must share one currency")

    total = Decimal("0")
    items = []
    for product, qty, unit_price in lines:
        if not product.is_active:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Product {product.id} is not available")
        if qty < product.moq:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, f"Product {product.id}: minimum order quantity is {product.moq}"
            )
        if qty > product.stock:
            raise HTTPException(
                status.HTTP_409_CONFLICT, f"Product {product.id}: only {product.stock} in stock"
            )
        product.stock -= qty
        total += (unit_price * qty).quantize(CENT)
        items.append(OrderItem(product_id=product.id, quantity=qty, unit_price=unit_price))

    order = Order(
        buyer_company_id=buyer_company_id,
        seller_company_id=seller_id,
        created_by=user_id,
        quote_id=quote_id,
        po_number=po_number,
        shipping_address=shipping_address,
        currency=currencies.pop(),
        total=total,
        status=OrderStatus.pending,
        items=items,
    )
    db.add(order)
    return order
