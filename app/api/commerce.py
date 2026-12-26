import json

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, get_optional_current_user
from app.db.database import get_db
from app.models.auth import User
from app.models.commerce import CartItem, Dish, Order, OrderItem, Restaurant
from app.schemas.commerce import CartItemCreate, CartItemUpdate, PlaceOrderRequest
from app.services.commerce import (
    CommerceError,
    calculate_dish_eta,
    cart_payload,
    create_preview,
    get_cart,
    cart_items,
    place_confirmed_order,
    dietary_compatible,
    validate_dish_for_user,
)
from app.services.order_simulator import advance_order_statuses

router = APIRouter(tags=["commerce"])


def error(exc: CommerceError):
    raise HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.get("/api/restaurants")
@router.get("/restaurants")
def search_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    vegetarian: bool | None = None,
    price: int | None = Query(default=None, ge=1, le=4),
    price_band: int | None = Query(default=None, ge=1, le=4),
    rating: float | None = Query(default=None, ge=0, le=5),
    max_eta_minutes: int | None = Query(default=None, ge=1),
    open_only: bool = False,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_current_user),
):
    stmt = select(Restaurant)
    if city:
        stmt = stmt.where(Restaurant.city.ilike(city))
    if cuisine:
        stmt = stmt.where(Restaurant.cuisine.ilike(cuisine))
    band = price if price is not None else price_band
    if band is not None:
        stmt = stmt.where(Restaurant.price_band == band)
    if rating is not None:
        stmt = stmt.where(Restaurant.rating >= rating)
    if open_only:
        stmt = stmt.where(Restaurant.is_open.is_(True))
    if vegetarian:
        vegetarian_ids = db.scalars(
            select(Dish.restaurant_id).where(Dish.veg_type == "veg").distinct()
        ).all()
        stmt = stmt.where(Restaurant.id.in_(vegetarian_ids))
    restaurants = db.scalars(stmt.order_by(Restaurant.rating.desc(), Restaurant.id)).all()
    eta_by_restaurant: dict[str, int] = {}
    if restaurants:
        dishes = db.scalars(
            select(Dish).where(Dish.restaurant_id.in_([restaurant.id for restaurant in restaurants]))
        ).all()
        restaurants_by_id = {restaurant.id: restaurant for restaurant in restaurants}
        for dish in dishes:
            if vegetarian and dish.veg_type != "veg":
                continue
            if user is not None and not _dish_allowed(dish, user):
                continue
            eta = calculate_dish_eta(db, restaurants_by_id[dish.restaurant_id], dish, user)
            eta_by_restaurant[dish.restaurant_id] = min(
                eta,
                eta_by_restaurant.get(dish.restaurant_id, eta),
            )
        if max_eta_minutes is not None:
            restaurants = [
                restaurant for restaurant in restaurants
                if eta_by_restaurant.get(restaurant.id, max_eta_minutes + 1) <= max_eta_minutes
            ]
    return [
        {
            "id": r.id,
            "name": r.name,
            "city": r.city,
            "cuisine": r.cuisine,
            "description": r.description,
            "latitude": r.latitude,
            "longitude": r.longitude,
            "rating": r.rating,
            "open_hours": r.open_hours,
            "is_open": r.is_open,
            "price_band": r.price_band,
            "eta_minutes": eta_by_restaurant.get(r.id),
        }
        for r in restaurants
    ]


def _dish_allowed(dish: Dish, user: User) -> bool:
    try:
        validate_dish_for_user(dish, user)
        return True
    except CommerceError:
        return False


@router.get("/api/restaurants/{restaurant_id}")
@router.get("/restaurants/{restaurant_id}")
def get_restaurant(
    restaurant_id: str,
    db: Session = Depends(get_db),
):
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    return search_restaurants(city=restaurant.city, db=db)[0] if False else {
        "id": restaurant.id,
        "name": restaurant.name,
        "city": restaurant.city,
        "cuisine": restaurant.cuisine,
        "description": restaurant.description,
        "latitude": restaurant.latitude,
        "longitude": restaurant.longitude,
        "rating": restaurant.rating,
        "open_hours": restaurant.open_hours,
        "is_open": restaurant.is_open,
        "price_band": restaurant.price_band,
    }


@router.get("/api/restaurants/{restaurant_id}/menu")
@router.get("/api/menu/{restaurant_id}")
@router.get("/menu/{restaurant_id}")
def get_menu(
    restaurant_id: str,
    diet: str | None = Query(default=None, pattern=r"^(veg|jain|eggetarian|nonveg)$"),
    allergens: str | None = None,
    max_price: int | None = Query(default=None, ge=0),
    min_price: int | None = Query(default=None, ge=0),
    spice_level: int | None = Query(default=None, ge=0, le=5),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    stmt = select(Dish).where(Dish.restaurant_id == restaurant_id)
    if max_price is not None:
        stmt = stmt.where(Dish.price <= max_price)
    if min_price is not None:
        stmt = stmt.where(Dish.price >= min_price)
    if spice_level is not None:
        stmt = stmt.where(Dish.spice_level == spice_level)
    dishes = db.scalars(stmt.order_by(Dish.price, Dish.id)).all()

    blocked = set()
    if allergens:
        blocked.update(item.strip().lower() for item in allergens.split(",") if item.strip())
    blocked.update(
        item.strip().lower()
        for item in json.loads(user.allergens)
        if item.strip()
    )

    result = []
    for dish in dishes:
        dish_allergens = set(json.loads(dish.allergens))
        try:
            validate_dish_for_user(dish, user)
        except CommerceError:
            continue
        if diet is not None and not dietary_compatible(dish, diet):
            continue
        if blocked.intersection(dish_allergens):
            continue
        result.append({
            "id": dish.id,
            "restaurant_id": dish.restaurant_id,
            "name": dish.name,
            "veg_type": dish.veg_type,
            "jain_friendly": dish.jain_friendly,
            "spice_level": dish.spice_level,
            "allergens": json.loads(dish.allergens),
            "price": dish.price,
            "prep_minutes": dish.prep_minutes,
            "rating": dish.rating,
        })
    return {"restaurant_id": restaurant_id, "items": result}


@router.get("/api/cart")
@router.get("/cart")
def view_cart(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return cart_payload(db, user)


@router.post("/api/cart/items")
@router.post("/cart/items")
@router.post("/api/cart")
def add_to_cart(
    payload: CartItemCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    dish = db.get(Dish, payload.dish_id)
    if dish is None:
        raise HTTPException(status_code=404, detail="Dish not found")
    try:
        validate_dish_for_user(dish, user)
    except CommerceError as exc:
        error(exc)

    cart = get_cart(db, user)
    existing_items = cart_items(db, cart)
    for _, existing_dish in existing_items:
        if existing_dish.restaurant_id != dish.restaurant_id:
            raise HTTPException(
                status_code=409,
                detail="Cart can contain dishes from only one restaurant",
            )
    existing = db.scalar(
        select(CartItem).where(
            CartItem.cart_id == cart.id,
            CartItem.dish_id == dish.id,
        )
    )
    if user.budget is not None:
        existing_quantity = existing.quantity if existing else 0
        prospective_total = sum(
            existing_dish.price * (
                payload.quantity + existing_quantity
                if existing_dish.id == dish.id
                else existing_item.quantity
            )
            for existing_item, existing_dish in existing_items
        )
        if not existing:
            prospective_total += dish.price * payload.quantity
        if prospective_total > user.budget:
            raise HTTPException(
                status_code=422,
                detail=f"Cart total exceeds your budget of ₹{int(user.budget)}",
            )
    if existing:
        existing.quantity = min(existing.quantity + payload.quantity, 100)
    else:
        db.add(CartItem(cart_id=cart.id, dish_id=dish.id, quantity=payload.quantity))
    db.commit()
    return cart_payload(db, user)


@router.patch("/api/cart/items/{item_id}")
@router.patch("/cart/items/{item_id}")
def update_cart_item(
    item_id: int,
    payload: CartItemUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    cart = get_cart(db, user)
    item = db.get(CartItem, item_id)
    if item is None or item.cart_id != cart.id:
        raise HTTPException(status_code=404, detail="Cart item not found")
    if user.budget is not None:
        prospective_total = sum(
            existing_dish.price * (
                payload.quantity
                if existing_item.id == item.id
                else existing_item.quantity
            )
            for existing_item, existing_dish in cart_items(db, cart)
        )
        if payload.quantity == 0:
            prospective_total = sum(
                existing_dish.price * existing_item.quantity
                for existing_item, existing_dish in cart_items(db, cart)
                if existing_item.id != item.id
            )
        if prospective_total > user.budget:
            raise HTTPException(
                status_code=422,
                detail=f"Cart total exceeds your budget of ₹{int(user.budget)}",
            )
    if payload.quantity == 0:
        db.delete(item)
    else:
        item.quantity = payload.quantity
    db.commit()
    return cart_payload(db, user)


@router.delete("/api/cart/items/{item_id}")
@router.delete("/cart/items/{item_id}")
def remove_cart_item(
    item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    cart = get_cart(db, user)
    item = db.get(CartItem, item_id)
    if item is None or item.cart_id != cart.id:
        raise HTTPException(status_code=404, detail="Cart item not found")
    db.delete(item)
    db.commit()
    return cart_payload(db, user)


@router.post("/api/orders/preview")
@router.post("/api/cart/preview")
@router.post("/orders/preview")
def preview_order(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        preview = create_preview(db, user)
        if user.budget is not None and preview["total"] > user.budget:
            raise CommerceError(
                f"Order total exceeds your budget of ₹{int(user.budget)}",
                422,
            )
        return preview
    except CommerceError as exc:
        error(exc)


@router.post("/api/orders")
@router.post("/orders/place")
@router.post("/orders")
def place_order(
    payload: PlaceOrderRequest | None = None,
    confirmation_id: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    value = confirmation_id if confirmation_id is not None else (payload.confirmation_id if payload else None)
    if not value:
        raise HTTPException(status_code=400, detail="confirmation_id is required")
    try:
        order = place_confirmed_order(db, user, value)
    except CommerceError as exc:
        error(exc)
    return order_payload(db, order)


def order_payload(db: Session, order: Order) -> dict:
    items = db.scalars(select(OrderItem).where(OrderItem.order_id == order.id)).all()
    return {
        "id": order.id,
        "status": order.status,
        "restaurant_id": order.restaurant_id,
        "items": [
            {
                "dish_id": item.dish_id,
                "name": item.name,
                "quantity": item.quantity,
                "unit_price": item.unit_price,
            }
            for item in items
        ],
        "subtotal": order.subtotal,
        "delivery_fee": order.delivery_fee,
        "total": order.total,
        "eta_minutes": order.eta_minutes,
        "created_at": order.created_at.isoformat(),
    }


@router.get("/api/orders")
@router.get("/orders")
def list_orders(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    orders = db.scalars(
        select(Order).where(Order.user_id == user.id).order_by(Order.created_at.desc())
    ).all()
    return [order_payload(db, order) for order in orders]


@router.get("/api/orders/{order_id}")
@router.get("/orders/{order_id}")
@router.get("/api/orders/{order_id}/track")
def track_order(
    order_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.user_id != user.id:
        raise HTTPException(status_code=403, detail="Order belongs to another user")
    advance_order_statuses(db)
    db.refresh(order)
    return order_payload(db, order)


@router.post("/api/orders/{order_id}/cancel")
@router.post("/orders/{order_id}/cancel")
def cancel_order(
    order_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.user_id != user.id:
        raise HTTPException(status_code=403, detail="Order belongs to another user")
    if order.status not in {"PLACED", "ACCEPTED", "PREPARING"}:
        raise HTTPException(status_code=409, detail="Order can no longer be cancelled")
    order.status = "CANCELLED"
    db.commit()
    db.refresh(order)
    return order_payload(db, order)
