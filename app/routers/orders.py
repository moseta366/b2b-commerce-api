from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_company, get_current_user, require_buyer
from ..models import Company, Order, OrderStatus, Product, User, UserRole
from ..schemas import OrderCreate, OrderOut, OrderStatusUpdate
from ..services import place_order, unit_price_for

router = APIRouter(prefix="/orders", tags=["Orders"])

S = OrderStatus
SELLER_FLOW = {S.pending: {S.confirmed, S.cancelled}, S.confirmed: {S.shipped, S.cancelled}, S.shipped: {S.delivered}}
BUYER_FLOW = {S.pending: {S.cancelled}}


@router.post("", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
def create_order(
    data: OrderCreate,
    user: User = Depends(get_current_user),
    buyer: Company = Depends(require_buyer),
    db: Session = Depends(get_db),
):
    # merge duplicate lines so tier pricing uses the combined quantity
    qty_by_product: dict[int, int] = {}
    for item in data.items:
        qty_by_product[item.product_id] = qty_by_product.get(item.product_id, 0) + item.quantity

    lines = []
    for product_id, qty in qty_by_product.items():
        product = db.get(Product, product_id)
        if not product or not product.is_active:
            raise HTTPException(404, f"Product {product_id} not found")
        lines.append((product, qty, unit_price_for(product, qty)))

    order = place_order(
        db,
        buyer_company_id=buyer.id,
        user_id=user.id,
        lines=lines,
        shipping_address=data.shipping_address,
        po_number=data.po_number,
    )
    db.commit()
    return order


@router.get("", response_model=list[OrderOut])
def list_orders(
    status_: OrderStatus | None = Query(None, alias="status"),
    skip: int = 0,
    limit: int = Query(20, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    stmt = select(Order)
    if user.role != UserRole.admin:
        stmt = stmt.where(
            (Order.buyer_company_id == user.company_id) | (Order.seller_company_id == user.company_id)
        )
    if status_:
        stmt = stmt.where(Order.status == status_)
    return db.scalars(stmt.order_by(Order.id.desc()).offset(skip).limit(limit)).all()


def _visible_order(db: Session, order_id: int, user: User) -> Order:
    order = db.get(Order, order_id)
    allowed = order and (
        user.role == UserRole.admin or user.company_id in (order.buyer_company_id, order.seller_company_id)
    )
    if not allowed:
        raise HTTPException(404, "Order not found")
    return order


@router.get("/{order_id}", response_model=OrderOut)
def get_order(order_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _visible_order(db, order_id, user)


@router.patch("/{order_id}/status", response_model=OrderOut)
def update_status(
    order_id: int,
    data: OrderStatusUpdate,
    user: User = Depends(get_current_user),
    company: Company = Depends(get_company),
    db: Session = Depends(get_db),
):
    order = _visible_order(db, order_id, user)
    flow = SELLER_FLOW if company.id == order.seller_company_id else BUYER_FLOW
    if data.status not in flow.get(order.status, set()):
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"Cannot move order from {order.status.value} to {data.status.value}"
        )
    if data.status == OrderStatus.cancelled:  # release reserved stock
        for item in order.items:
            db.get(Product, item.product_id).stock += item.quantity
    order.status = data.status
    db.commit()
    return order
