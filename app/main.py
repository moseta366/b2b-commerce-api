from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select

from .config import settings
from .database import Base, SessionLocal, engine
from .models import User, UserRole
from .routers import auth, companies, orders, products, rfq, scrape, discovery
from .security import hash_password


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


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)  # use Alembic migrations for production
    bootstrap_admin()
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
