import json

from app.models.auth import Address, User
from app.schemas.profile import AddressOut, ProfileOut


def normalized_allergens(value: list[str] | str) -> list[str]:
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            parsed = []
        value = parsed
    return sorted({item.strip().lower() for item in value if item.strip()})


def profile_out(user: User) -> ProfileOut:
    return ProfileOut(
        id=user.id,
        email=user.email,
        name=user.name,
        diet=user.diet,
        allergens=normalized_allergens(user.allergens),
        city=user.city,
        budget=user.budget,
        addresses=[
            AddressOut(
                id=address.id,
                label=address.label,
                line1=address.line1,
                city=address.city,
                latitude=address.latitude,
                longitude=address.longitude,
                is_default=address.is_default,
            )
            for address in user.addresses
        ],
    )
