import csv
import io
from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..deps import get_company, get_current_user
from ..discovery import run_discovery
from ..models import Company, DealerLead, DiscoveryJob, User, utcnow
from ..schemas import DealerLeadOut, DiscoveryJobOut, DiscoveryRequest, LeadStatusUpdate

router = APIRouter(tags=["Dealer discovery"])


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
    return job


def _lead_query(company_id, job_id, status_, min_score):
    stmt = select(DealerLead).where(DealerLead.company_id == company_id, DealerLead.score >= min_score)
    if job_id:
        stmt = stmt.where(DealerLead.job_id == job_id)
    if status_:
        stmt = stmt.where(DealerLead.status == status_)
    return stmt.order_by(DealerLead.score.desc(), DealerLead.id.desc())


@router.get("/dealer-leads", response_model=list[DealerLeadOut])
def list_leads(
    job_id: int | None = None,
    status_: str | None = Query(None, alias="status"),
    min_score: int = 0,
    skip: int = 0,
    limit: int = Query(50, le=200),
    company: Company = Depends(get_company),
    db: Session = Depends(get_db),
):
    return db.scalars(_lead_query(company.id, job_id, status_, min_score).offset(skip).limit(limit)).all()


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
    for lead in db.scalars(_lead_query(company.id, job_id, status_, min_score)).all():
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
