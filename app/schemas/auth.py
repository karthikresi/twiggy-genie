from pydantic import BaseModel, ConfigDict, Field

from app.core.config import DEFAULT_BUDGET
from app.schemas.profile import AddressOut, ProfileOut


class EvalTokenRequest(BaseModel):
    diet: str = Field(pattern=r"^(veg|jain|eggetarian|nonveg)$")
    allergens: list[str] = Field(default_factory=list)
    city: str
    budget: float = Field(default=DEFAULT_BUDGET, ge=0)


class TokenResponse(BaseModel):
    token: str
    access_token: str
    token_type: str = "bearer"
    expires_in: int = 86400
    user: ProfileOut


class RegisterRequest(BaseModel):
    email: str
    password: str = Field(min_length=8)
    name: str | None = Field(default=None, max_length=255)
    diet: str = Field(default="veg", pattern=r"^(veg|jain|eggetarian|nonveg)$")
    allergens: list[str] = Field(default_factory=list)
    city: str = ""
    budget: float = Field(default=DEFAULT_BUDGET, ge=0)


class LoginRequest(BaseModel):
    email: str
    password: str
