import json

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.api.profile_service import normalized_allergens, profile_out
from app.core.config import settings
from app.core.security import (
    create_token,
    hash_token,
    hash_password,
    token_expiry,
    verify_password,
)
from app.db.database import get_db
from app.models.auth import AuthToken, User
from app.schemas.auth import EvalTokenRequest, LoginRequest, RegisterRequest, TokenResponse

router = APIRouter(tags=["authentication"])


def _issue_token(db: Session, user: User) -> TokenResponse:
    token = create_token()
    db.add(
        AuthToken(
            user_id=user.id,
            token_hash=hash_token(token),
            expires_at=token_expiry(settings.token_ttl_hours),
        )
    )
    db.commit()
    return TokenResponse(
        token=token,
        access_token=token,
        expires_in=settings.token_ttl_hours * 3600,
        user=profile_out(user),
    )


@router.post("/api/eval/token", response_model=TokenResponse)
def eval_token(payload: EvalTokenRequest, db: Session = Depends(get_db)):
    user = User(
        diet=payload.diet,
        allergens=json.dumps(normalized_allergens(payload.allergens)),
        city=payload.city,
        budget=payload.budget,
    )
    db.add(user)
    db.flush()
    return _issue_token(db, user)


@router.post("/api/auth/register", response_model=TokenResponse)
def register(payload: RegisterRequest, db: Session = Depends(get_db)):
    normalized_email = payload.email.strip().lower()
    if db.scalar(select(User).where(User.email == normalized_email)):
        raise HTTPException(status_code=409, detail="Email is already registered")
    user = User(
        email=normalized_email,
        password_hash=hash_password(payload.password),
        name=payload.name,
        diet=payload.diet,
        allergens=json.dumps(normalized_allergens(payload.allergens)),
        city=payload.city,
        budget=payload.budget,
    )
    db.add(user)
    db.flush()
    return _issue_token(db, user)


@router.post("/api/auth/login", response_model=TokenResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    normalized_email = payload.email.strip().lower()
    user = db.scalar(select(User).where(User.email == normalized_email))
    if user is None or not user.password_hash or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    return _issue_token(db, user)
