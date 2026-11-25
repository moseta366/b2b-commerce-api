from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..deps import require_admin, require_seller
from ..models import Category, Company, PriceTier, Product
from ..schemas import (
    CategoryCreate,
    CategoryOut,
    PriceQuoteOut,
    ProductCreate,
    ProductOut,
    ProductUpdate,
)
from ..services import CENT, unit_price_for

router = APIRouter(tags=["Catalog"])


# ---------- Categories ----------
@router.get("/categories", response_model=list[CategoryOut])
def list_categories(db: Session = Depends(get_db)):
    return db.scalars(select(Category).order_by(Category.name)).all()


@router.post(
    "/categories",
    response_model=CategoryOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
def create_category(data: CategoryCreate, db: Session = Depends(get_db)):
    cat = Category(name=data.name)
    db.add(cat)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Category already exists")
    return cat


# ---------- Products ----------
@router.get("/products", response_model=list[ProductOut])
def search_products(
    q: str | None = Query(None, description="Search name / SKU"),
    category_id: int | None = None,
    seller_id: int | None = None,
    in_stock: bool = False,
    skip: int = 0,
    limit: int = Query(20, le=100),
    db: Session = Depends(get_db),
):
    stmt = select(Product).where(Product.is_active.is_(True))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(Product.name.ilike(like) | Product.sku.ilike(like))
    if category_id:
        stmt = stmt.where(Product.category_id == category_id)
    if seller_id:
        stmt = stmt.where(Product.seller_id == seller_id)
    if in_stock:
        stmt = stmt.where(Product.stock > 0)
    return db.scalars(stmt.order_by(Product.id.desc()).offset(skip).limit(limit)).all()


@router.get("/products/{product_id}", response_model=ProductOut)
def get_product(product_id: int, db: Session = Depends(get_db)):
    product = db.get(Product, product_id)
    if not product or not product.is_active:
        raise HTTPException(404, "Product not found")
    return product


@router.get("/products/{product_id}/price", response_model=PriceQuoteOut)
def price_for_quantity(product_id: int, quantity: int = Query(gt=0), db: Session = Depends(get_db)):
    product = db.get(Product, product_id)
    if not product or not product.is_active:
        raise HTTPException(404, "Product not found")
    unit = unit_price_for(product, quantity)
    return PriceQuoteOut(
        product_id=product.id,
        quantity=quantity,
        unit_price=unit,
        total=(unit * quantity).quantize(CENT),
        currency=product.currency,
    )


@router.post("/products", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
def create_product(
    data: ProductCreate, seller: Company = Depends(require_seller), db: Session = Depends(get_db)
):
    if settings.require_seller_verification and not seller.verified:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your company must be verified before listing products")
    if data.category_id and not db.get(Category, data.category_id):
        raise HTTPException(400, "Unknown category")
    product = Product(
        seller_id=seller.id,
        **data.model_dump(exclude={"tiers"}),
        tiers=[PriceTier(**t.model_dump()) for t in data.tiers],
    )
    db.add(product)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "SKU already exists for your company")
    return product


@router.patch("/products/{product_id}", response_model=ProductOut)
def update_product(
    product_id: int,
    data: ProductUpdate,
    seller: Company = Depends(require_seller),
    db: Session = Depends(get_db),
):
    product = db.get(Product, product_id)
    if not product or product.seller_id != seller.id:
        raise HTTPException(404, "Product not found")
    changes = data.model_dump(exclude_unset=True, exclude={"tiers"})
    for key, value in changes.items():
        setattr(product, key, value)
    if data.tiers is not None:
        product.tiers = [PriceTier(**t.model_dump()) for t in data.tiers]
    db.commit()
    return product


@router.delete("/products/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_product(
    product_id: int, seller: Company = Depends(require_seller), db: Session = Depends(get_db)
):
    """Soft delete ? keeps order history intact."""
    product = db.get(Product, product_id)
    if not product or product.seller_id != seller.id:
        raise HTTPException(404, "Product not found")
    product.is_active = False
    db.commit()
