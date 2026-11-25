from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_current_user, require_owner
from ..models import Company, User, UserRole
from ..schemas import RegisterRequest, TeamMemberCreate, Token, UserOut
from ..security import create_access_token, hash_password, verify_password

router = APIRouter(prefix="/auth", tags=["Auth"])


def _email_taken(db: Session, email: str) -> bool:
    return db.scalar(select(User.id).where(User.email == email.lower())) is not None


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register(data: RegisterRequest, db: Session = Depends(get_db)):
    """Registers a company together with its first (owner) user."""
    if _email_taken(db, data.email):
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")
    company = Company(
        name=data.company_name, type=data.company_type, tax_id=data.tax_id, country=data.country
    )
    user = User(
        email=data.email.lower(),
        hashed_password=hash_password(data.password),
        full_name=data.full_name,
        role=UserRole.owner,
        company=company,
    )
    db.add_all([company, user])
    db.commit()
    return user


@router.post("/login", response_model=Token)
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == form.username.lower()))
    if not user or not user.is_active or not verify_password(form.password, user.hashed_password):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect email or password")
    return Token(access_token=create_access_token(user.id))


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


@router.post("/team", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def add_team_member(
    data: TeamMemberCreate, owner: User = Depends(require_owner), db: Session = Depends(get_db)
):
    if _email_taken(db, data.email):
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")
    member = User(
        email=data.email.lower(),
        hashed_password=hash_password(data.password),
        full_name=data.full_name,
        role=UserRole.member,
        company_id=owner.company_id,
    )
    db.add(member)
    db.commit()
    return member


@router.get("/team", response_model=list[UserOut])
def list_team(owner: User = Depends(require_owner), db: Session = Depends(get_db)):
    return db.scalars(select(User).where(User.company_id == owner.company_id)).all()
