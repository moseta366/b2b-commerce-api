from datetime import timedelta
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..deps import get_company, get_current_user
from ..models import Company, ScrapedProfile, User, utcnow
from ..schemas import ScrapedProfileOut, ScrapeRequest
from ..scraper import ScrapeError, scrape_seller

router = APIRouter(prefix="/seller-scrape", tags=["Seller data (web scraping)"])


@router.post("", response_model=ScrapedProfileOut, status_code=status.HTTP_201_CREATED)
def scrape_website(
    body: ScrapeRequest,
    user: User = Depends(get_current_user),
    company: Company = Depends(get_company),
    db: Session = Depends(get_db),
):
    """Extract public business info (name, contacts, GSTIN, social links, products)
    from a seller's website. Results are unverified and stored for review."""
    since = utcnow() - timedelta(hours=1)
    used = db.scalar(
        select(func.count(ScrapedProfile.id)).where(
            ScrapedProfile.company_id == company.id, ScrapedProfile.created_at >= since
        )
    )
    if used >= settings.scrape_hourly_limit:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Scrape limit reached, try again later")

    url = str(body.url)
    domain = (urlparse(url).hostname or "")[:255]
    error = None
    try:
        data = scrape_seller(url)
        row = ScrapedProfile(company_id=company.id, requested_by=user.id, url=url, domain=domain,
                             status="done", data=data)
    except ScrapeError as exc:
        error = exc
        row = ScrapedProfile(company_id=company.id, requested_by=user.id, url=url, domain=domain,
                             status="failed", data={"error": exc.message})
    db.add(row)
    db.commit()
    if error:
        raise HTTPException(error.status_code, error.message)
    return row


@router.get("", response_model=list[ScrapedProfileOut])
def list_scrapes(
    domain: str | None = None,
    skip: int = 0,
    limit: int = Query(20, le=100),
    company: Company = Depends(get_company),
    db: Session = Depends(get_db),
):
    stmt = select(ScrapedProfile).where(ScrapedProfile.company_id == company.id)
    if domain:
        stmt = stmt.where(ScrapedProfile.domain == domain.lower())
    return db.scalars(stmt.order_by(ScrapedProfile.id.desc()).offset(skip).limit(limit)).all()


@router.get("/{scrape_id}", response_model=ScrapedProfileOut)
def get_scrape(scrape_id: int, company: Company = Depends(get_company), db: Session = Depends(get_db)):
    row = db.get(ScrapedProfile, scrape_id)
    if not row or row.company_id != company.id:
        raise HTTPException(404, "Scrape result not found")
    return row
