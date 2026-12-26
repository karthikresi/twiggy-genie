import hashlib
import json
import math
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.auth import Address, User
from app.models.commerce import (
    Cart,
    CartItem,
    Dish,
    Order,
    OrderConfirmation,
    OrderItem,
    Restaurant,
)


class CommerceError(Exception):
    def __init__(self, detail: str, status_code: int = 400):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _allergens(value: str | Iterable[str]) -> set[str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            value = []
    return {str(item).strip().lower() for item in value if str(item).strip()}


def dietary_compatible(dish: Dish, diet: str) -> bool:
    if diet == "jain":
        return dish.veg_type == "veg" and dish.jain_friendly
    if diet == "veg":
        return dish.veg_type == "veg"
    if diet == "eggetarian":
        return dish.veg_type in {"veg", "egg"}
    return True


def validate_dish_for_user(dish: Dish, user: User) -> None:
    if not dietary_compatible(dish, user.diet):
        raise CommerceError(
            f"{dish.name} is incompatible with the '{user.diet}' dietary preference",
            422,
        )
    found = _allergens(user.allergens).intersection(_allergens(dish.allergens))
    if found:
        raise CommerceError(
            f"{dish.name} contains blocked allergen(s): {', '.join(sorted(found))}",
            422,
        )


def get_cart(db: Session, user: User) -> Cart:
    cart = db.scalar(select(Cart).where(Cart.user_id == user.id))
    if cart is None:
        cart = Cart(user_id=user.id)
        db.add(cart)
        db.commit()
        db.refresh(cart)
    return cart


def cart_items(db: Session, cart: Cart) -> list[tuple[CartItem, Dish]]:
    item_rows = db.scalars(select(CartItem).where(CartItem.cart_id == cart.id)).all()
    result = []
    for item in item_rows:
        dish = db.get(Dish, item.dish_id)
        if dish is not None:
            result.append((item, dish))
    return sorted(result, key=lambda pair: pair[0].id)


def validate_cart(db: Session, user: User) -> list[tuple[CartItem, Dish]]:
    cart = get_cart(db, user)
    items = cart_items(db, cart)
    if not items:
        raise CommerceError("Cart is empty", 422)
    restaurant_ids = {dish.restaurant_id for _, dish in items}
    if len(restaurant_ids) != 1:
        raise CommerceError("A cart can contain dishes from only one restaurant", 422)
    restaurant = db.get(Restaurant, next(iter(restaurant_ids)))
    if restaurant is None or not restaurant.is_open:
        raise CommerceError("The restaurant is closed and cannot accept orders", 409)
    for _, dish in items:
        validate_dish_for_user(dish, user)
    return items


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius_km = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    delta_lat = math.radians(lat2 - lat1)
    delta_lng = math.radians(lng2 - lng1)
    a = math.sin(delta_lat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(delta_lng / 2) ** 2
    return 2 * radius_km * math.asin(min(1, math.sqrt(a)))


def calculate_eta(db: Session, restaurant: Restaurant, items: list[tuple[CartItem, Dish]], user: User) -> tuple[int, dict]:
    address = db.scalar(
        select(Address)
        .where(Address.user_id == user.id)
        .order_by(Address.is_default.desc(), Address.id)
    )
    location_source = "default_city_assumption"
    if address and address.latitude is not None and address.longitude is not None:
        distance = haversine_km(
            restaurant.latitude,
            restaurant.longitude,
            address.latitude,
            address.longitude,
        )
        location_source = "address_coordinates"
    else:
        distance = 5.0
    travel_minutes = math.ceil(distance / 25 * 60)
    prep_minutes = max(dish.prep_minutes for _, dish in items)
    return prep_minutes + travel_minutes, {
        "distance_km": round(distance, 2),
        "travel_minutes": travel_minutes,
        "prep_minutes": prep_minutes,
        "assumption": "Straight-line distance; 25 km/h travel speed",
        "location_source": location_source,
    }


def calculate_dish_eta(
    db: Session,
    restaurant: Restaurant,
    dish: Dish,
    user: User | None = None,
) -> int:
    address = None
    if user is not None:
        address_cache = db.info.setdefault("eta_addresses", {})
        if user.id not in address_cache:
            address_cache[user.id] = db.scalar(
                select(Address)
                .where(Address.user_id == user.id)
                .order_by(Address.is_default.desc(), Address.id)
            )
        address = address_cache[user.id]
    if address and address.latitude is not None and address.longitude is not None:
        distance = haversine_km(
            restaurant.latitude,
            restaurant.longitude,
            address.latitude,
            address.longitude,
        )
    else:
        distance = 5.0
    travel_minutes = math.ceil(distance / 25 * 60)
    return dish.prep_minutes + travel_minutes


def cart_payload(db: Session, user: User) -> dict:
    cart = get_cart(db, user)
    items = cart_items(db, cart)
    subtotal = sum(dish.price * item.quantity for item, dish in items)
    eta = None
    eta_details = None
    if items:
        restaurant = db.get(Restaurant, items[0][1].restaurant_id)
        if restaurant:
            eta, eta_details = calculate_eta(db, restaurant, items, user)
    return {
        "cart_id": cart.id,
        "items": [
            {
                "id": item.id,
                "dish_id": dish.id,
                "name": dish.name,
                "restaurant_id": dish.restaurant_id,
                "quantity": item.quantity,
                "unit_price": dish.price,
                "subtotal": dish.price * item.quantity,
            }
            for item, dish in items
        ],
        "subtotal": subtotal,
        "delivery_fee": 0,
        "total": subtotal,
        "eta_minutes": eta,
        "eta_details": eta_details,
    }


def cart_state_hash(db: Session, user: User) -> str:
    cart = get_cart(db, user)
    items = [
        {"dish_id": dish.id, "quantity": item.quantity}
        for item, dish in cart_items(db, cart)
    ]
    raw = json.dumps(items, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def create_preview(db: Session, user: User) -> dict:
    items = validate_cart(db, user)
    restaurant_id = items[0][1].restaurant_id
    restaurant = db.get(Restaurant, restaurant_id)
    subtotal = sum(dish.price * item.quantity for item, dish in items)
    if user.budget is not None and subtotal > user.budget:
        raise CommerceError(f"Order total exceeds your budget of ₹{int(user.budget)}", 422)
    eta, eta_details = calculate_eta(db, restaurant, items, user)
    confirmation_id = secrets.token_urlsafe(32)
    db.add(
        OrderConfirmation(
            confirmation_id=confirmation_id,
            user_id=user.id,
            cart_hash=cart_state_hash(db, user),
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        )
    )
    db.commit()
    return {
        "confirmation_id": confirmation_id,
        "expires_in_minutes": 10,
        "restaurant_id": restaurant_id,
        "restaurant_name": restaurant.name,
        "items": [
            {
                "dish_id": dish.id,
                "name": dish.name,
                "quantity": item.quantity,
                "unit_price": dish.price,
                "subtotal": dish.price * item.quantity,
            }
            for item, dish in items
        ],
        "subtotal": subtotal,
        "delivery_fee": 0,
        "total": subtotal,
        "eta_minutes": eta,
        "eta_details": eta_details,
    }


def place_confirmed_order(db: Session, user: User, confirmation_id: str) -> Order:
    record = db.scalar(
        select(OrderConfirmation).where(OrderConfirmation.confirmation_id == confirmation_id)
    )
    if record is None:
        raise CommerceError("Invalid confirmation ID", 404)
    if record.user_id != user.id:
        raise CommerceError("Confirmation ID belongs to another user", 403)
    expires = record.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires <= datetime.now(timezone.utc):
        raise CommerceError("Confirmation ID has expired", 410)
    if record.used_at is not None:
        raise CommerceError("Confirmation ID has already been used", 409)
    items = validate_cart(db, user)
    if record.cart_hash != cart_state_hash(db, user):
        raise CommerceError("Cart changed after preview; preview the updated cart again", 409)

    restaurant_id = items[0][1].restaurant_id
    restaurant = db.get(Restaurant, restaurant_id)
    subtotal = sum(dish.price * item.quantity for item, dish in items)
    if user.budget is not None and subtotal > user.budget:
        raise CommerceError(f"Order total exceeds your budget of ₹{int(user.budget)}", 422)
    eta, _ = calculate_eta(db, restaurant, items, user)
    order = Order(
        id=str(uuid.uuid4()),
        user_id=user.id,
        status="PLACED",
        subtotal=subtotal,
        delivery_fee=0,
        total=subtotal,
        eta_minutes=eta,
        restaurant_id=restaurant_id,
    )
    db.add(order)
    db.flush()
    for item, dish in items:
        db.add(
            OrderItem(
                order_id=order.id,
                dish_id=dish.id,
                name=dish.name,
                unit_price=dish.price,
                quantity=item.quantity,
            )
        )
    record.used_at = datetime.now(timezone.utc)
    for item, _ in items:
        db.delete(item)
    db.commit()
    db.refresh(order)
    return order
