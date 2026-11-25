import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from .database import get_db
from .models import Company, CompanyType, User, UserRole
from .security import decode_token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> User:
    creds_error = HTTPException(
        status.HTTP_401_UNAUTHORIZED, "Invalid or expired token", headers={"WWW-Authenticate": "Bearer"}
    )
    try:
        user_id = int(decode_token(token)["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise creds_error
    user = db.get(User, user_id)
    if not user or not user.is_active:
        raise creds_error
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != UserRole.admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Platform admin only")
    return user


def require_owner(user: User = Depends(get_current_user)) -> User:
    if user.role != UserRole.owner:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Company owner only")
    return user


def get_company(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Company:
    if not user.company_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Account is not linked to a company")
    return db.get(Company, user.company_id)


def require_buyer(company: Company = Depends(get_company)) -> Company:
    if company.type not in (CompanyType.buyer, CompanyType.both):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Buyer account required")
    return company


def require_seller(company: Company = Depends(get_company)) -> Company:
    if company.type not in (CompanyType.seller, CompanyType.both):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Seller account required")
    return company
