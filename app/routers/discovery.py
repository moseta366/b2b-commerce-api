import csv
import io
from typing import Literal
from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..deps import get_company, get_current_user
from ..discovery import normalize_location, run_discovery
from ..models import Company, DealerLead, DiscoveryJob, User, utcnow
from ..schemas import DealerLeadOut, DiscoveryJobOut, DiscoveryRequest, LeadStatusUpdate

router = APIRouter(tags=["Dealer discovery"])

STUCK_AFTER_MINUTES = 6  # a normal search ends within about 2 minutes


@router.post("/dealer-discovery", response_model=DiscoveryJobOut, status_code=status.HTTP_202_ACCEPTED)
def start_discovery(
    body: DiscoveryRequest,
    background: BackgroundTasks,
    user: User = Depends(get_current_user),
    company: Company = Depends(get_company),
    db: Session = Depends(get_db),
):
    """Paste a company website URL: finds dealers for its product category in the background
    and stores their public contact details as leads. Poll GET /dealer-discovery/{id}."""
    if not settings.tavily_api_key:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Dealer search is not configured on this server")
    since = utcnow() - timedelta(days=1)
    used = db.scalar(
        select(func.count(DiscoveryJob.id)).where(DiscoveryJob.company_id == company.id, DiscoveryJob.created_at >= since)
    )
    if used >= settings.discovery_daily_limit:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Daily dealer-discovery limit reached")
    job = DiscoveryJob(
        company_id=company.id, requested_by=user.id, source_url=str(body.url),
        category=(body.category or "").strip().lower() or None,
        location=(body.location or "").strip() or None,
        max_dealers=body.max_dealers,
    )
    db.add(job)
    db.commit()
    background.add_task(run_discovery, job.id)
    return job


@router.get("/dealer-discovery/{job_id}", response_model=DiscoveryJobOut)
def get_job(job_id: int, company: Company = Depends(get_company), db: Session = Depends(get_db)):
    job = db.get(DiscoveryJob, job_id)
    if not job or job.company_id != company.id:
        raise HTTPException(404, "Job not found")
    # A search that is still "running" long after it should have stopped (server restart, crash) is closed.
    if job.status in ("queued", "running") and utcnow() - job.created_at > timedelta(minutes=STUCK_AFTER_MINUTES):
        job.status = "failed"
        job.error = "This search took too long and was stopped. Please search again."
        job.finished_at = utcnow()
        db.commit()
        db.refresh(job)
    return job


def _same_search_job_ids(db, company_id, job_id):
    """Earlier searches of this company for the same product and place (their uncalled dealers are shown again)."""
    job = db.get(DiscoveryJob, job_id) if job_id else None
    if not job or job.company_id != company_id:
        return []
    def key(j):
        return ((j.category or "").strip().lower(), (normalize_location((j.location or "").strip()) or "").lower())
    mine = key(job)
    others = db.scalars(select(DiscoveryJob).where(DiscoveryJob.company_id == company_id, DiscoveryJob.id != job.id))
    return [j.id for j in others if key(j) == mine]


def _lead_query(company_id, job_id, status_, min_score, earlier_job_ids=(), scope="uncalled"):
    stmt = select(DealerLead).where(DealerLead.company_id == company_id, DealerLead.score >= min_score)
    if scope == "all":
        job_id = None  # everything this company has saved, from every search
    elif scope == "search":
        earlier_job_ids = ()
    if job_id:
        # This search's dealers, plus dealers from earlier same searches that still have no call result.
        own = DealerLead.job_id == job_id
        if earlier_job_ids:
            own = or_(own, and_(DealerLead.job_id.in_(list(earlier_job_ids)), DealerLead.status == "new"))
        stmt = stmt.where(own)
    if status_:
        stmt = stmt.where(DealerLead.status == status_)
    return stmt.order_by(DealerLead.score.desc(), DealerLead.id.desc())


@router.get("/dealer-leads", response_model=list[DealerLeadOut])
def list_leads(
    job_id: int | None = None,
    status_: str | None = Query(None, alias="status"),
    min_score: int = 0,
    skip: int = 0,
    limit: int = Query(200, le=200),
    scope: Literal["uncalled", "all", "search"] = "uncalled",  # all = every saved dealer; search = only this search
    company: Company = Depends(get_company),
    db: Session = Depends(get_db),
):
    earlier = _same_search_job_ids(db, company.id, job_id)
    return db.scalars(_lead_query(company.id, job_id, status_, min_score, earlier, scope).offset(skip).limit(limit)).all()


def _csv_safe(value) -> str:
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text  # stops spreadsheet formula injection


@router.get("/dealer-leads/export.csv")
def export_leads(
    job_id: int | None = None,
    status_: str | None = Query(None, alias="status"),
    min_score: int = 0,
    company: Company = Depends(get_company),
    db: Session = Depends(get_db),
):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["name", "website", "emails", "phones", "gstins", "address", "score", "status"])
    earlier = _same_search_job_ids(db, company.id, job_id)
    for lead in db.scalars(_lead_query(company.id, job_id, status_, min_score, earlier)).all():
        writer.writerow([_csv_safe(x) for x in (
            lead.name, lead.website, "; ".join(lead.emails), "; ".join(lead.phones),
            "; ".join(lead.gstins), lead.address, lead.score, lead.status)])
    return Response(out.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=dealer-leads.csv"})


@router.patch("/dealer-leads/{lead_id}", response_model=DealerLeadOut)
def update_lead(lead_id: int, body: LeadStatusUpdate, company: Company = Depends(get_company),
                db: Session = Depends(get_db)):
    lead = db.get(DealerLead, lead_id)
    if not lead or lead.company_id != company.id:
        raise HTTPException(404, "Lead not found")
    lead.status = body.status
    db.commit()
    return lead
