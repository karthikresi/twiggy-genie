import json

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.api.profile_service import normalized_allergens, profile_out
from app.db.database import get_db
from app.models.auth import Address, User
from app.schemas.profile import AddressCreate, AddressOut, AddressUpdate, ProfileOut, ProfileUpdate

router = APIRouter(prefix="/api", tags=["profiles"])


@router.get("/users/me", response_model=ProfileOut)
@router.get("/profile", response_model=ProfileOut)
def get_profile(user: User = Depends(get_current_user)):
    return profile_out(user)


@router.patch("/users/me", response_model=ProfileOut)
@router.patch("/profile", response_model=ProfileOut)
def update_profile(
    payload: ProfileUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    for field, value in payload.model_dump(exclude_unset=True).items():
        if field == "allergens":
            value = json.dumps(normalized_allergens(value))
        setattr(user, field, value)
    db.commit()
    db.refresh(user)
    return profile_out(user)


@router.post("/users/me/addresses", response_model=AddressOut)
@router.post("/profile/addresses", response_model=AddressOut)
def create_address(
    payload: AddressCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if payload.is_default:
        for address in user.addresses:
            address.is_default = False
    address = Address(user_id=user.id, **payload.model_dump())
    db.add(address)
    db.commit()
    db.refresh(address)
    return AddressOut.model_validate(address)


@router.patch("/users/me/addresses/{address_id}", response_model=AddressOut)
@router.patch("/profile/addresses/{address_id}", response_model=AddressOut)
def update_address(
    address_id: int,
    payload: AddressUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    address = next((item for item in user.addresses if item.id == address_id), None)
    if address is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Address not found")
    if payload.is_default:
        for item in user.addresses:
            item.is_default = False
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(address, field, value)
    db.commit()
    db.refresh(address)
    return AddressOut.model_validate(address)


@router.delete("/users/me/addresses/{address_id}", status_code=status.HTTP_204_NO_CONTENT)
@router.delete("/profile/addresses/{address_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_address(
    address_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    address = next((item for item in user.addresses if item.id == address_id), None)
    if address is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Address not found")
    db.delete(address)
    db.commit()
