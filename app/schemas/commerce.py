from pydantic import BaseModel, Field


class CartItemCreate(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=100)


class CartItemUpdate(BaseModel):
    quantity: int = Field(ge=0, le=100)


class PlaceOrderRequest(BaseModel):
    confirmation_id: str
