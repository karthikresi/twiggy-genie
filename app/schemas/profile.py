from pydantic import BaseModel, ConfigDict, Field

from app.core.config import DEFAULT_BUDGET


class AddressCreate(BaseModel):
    label: str = "Home"
    line1: str
    city: str
    latitude: float | None = None
    longitude: float | None = None
    is_default: bool = False


class AddressUpdate(BaseModel):
    label: str | None = Field(default=None, max_length=80)
    line1: str | None = Field(default=None, min_length=1, max_length=255)
    city: str | None = Field(default=None, min_length=1, max_length=80)
    latitude: float | None = None
    longitude: float | None = None
    is_default: bool | None = None


class AddressOut(AddressCreate):
    model_config = ConfigDict(from_attributes=True)
    id: int


class ProfileUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=255)
    diet: str | None = Field(default=None, pattern=r"^(veg|jain|eggetarian|nonveg)$")
    allergens: list[str] | None = None
    city: str | None = None
    budget: float = Field(default=DEFAULT_BUDGET, ge=0)


class ProfileOut(BaseModel):
    id: int
    email: str | None = None
    name: str | None = None
    diet: str
    allergens: list[str]
    city: str
    budget: float = DEFAULT_BUDGET
    addresses: list[AddressOut] = Field(default_factory=list)
