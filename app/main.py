from contextlib import asynccontextmanager

import logging
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select, update

from .config import settings
from .database import Base, SessionLocal, engine
from .models import DiscoveryJob, User, UserRole, utcnow
from .routers import auth, companies, orders, products, rfq, scrape, discovery
from .security import hash_password

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")  # shows timings in Render logs


def bootstrap_admin() -> None:
    if not (settings.first_admin_email and settings.first_admin_password):
        return
    with SessionLocal() as db:
        if db.scalar(select(User.id).where(User.email == settings.first_admin_email.lower())):
            return
        db.add(
            User(
                email=settings.first_admin_email.lower(),
                hashed_password=hash_password(settings.first_admin_password),
                full_name="Platform Admin",
                role=UserRole.admin,
            )
        )
        db.commit()


def fail_stale_jobs() -> int:
    """A search runs inside this server process. If the server restarted (free hosting does this), the search died
    with it and its job would stay 'running' forever, so mark such jobs failed with a clear message."""
    try:
        with SessionLocal() as db:
            result = db.execute(
                update(DiscoveryJob)
                .where(DiscoveryJob.status.in_(("queued", "running")))
                .values(status="failed", finished_at=utcnow(),
                        error="The server restarted while this search was running. Please search again.")
            )
            db.commit()
            return result.rowcount or 0
    except Exception:  # never stop the server from starting because of this clean-up
        return 0


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)  # use Alembic migrations for production
    bootstrap_admin()
    fail_stale_jobs()
    yield


app = FastAPI(title=settings.app_name, version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"]
)

for r in (auth.router, companies.router, products.router, rfq.router, orders.router, scrape.router, discovery.router):
    app.include_router(r, prefix="/api/v1")


@app.get("/health", tags=["Meta"])
def health():
    return {"status": "ok"}
