from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_company, require_admin
from ..models import Company
from ..schemas import CompanyOut

router = APIRouter(tags=["Companies"])


@router.get("/companies/me", response_model=CompanyOut)
def my_company(company: Company = Depends(get_company)):
    return company


@router.get("/admin/companies", response_model=list[CompanyOut], dependencies=[Depends(require_admin)])
def list_companies(
    verified: bool | None = None, skip: int = 0, limit: int = 50, db: Session = Depends(get_db)
):
    q = select(Company).order_by(Company.id).offset(skip).limit(min(limit, 200))
    if verified is not None:
        q = q.where(Company.verified == verified)
    return db.scalars(q).all()


@router.post(
    "/admin/companies/{company_id}/verify", response_model=CompanyOut, dependencies=[Depends(require_admin)]
)
def verify_company(company_id: int, verified: bool = True, db: Session = Depends(get_db)):
    company = db.get(Company, company_id)
    if not company:
        raise HTTPException(404, "Company not found")
    company.verified = verified
    db.commit()
    return company
