import json
import os
from datetime import datetime, timezone

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_token
from app.db.database import SessionLocal
from app.models.auth import AuthToken, User
from app.models.commerce import CartItem, Dish, Order, OrderItem, Restaurant
from app.services.commerce import (
    CommerceError,
    cart_payload,
    calculate_dish_eta,
    create_preview,
    get_cart,
    place_confirmed_order,
    validate_dish_for_user,
)
from app.services.order_simulator import advance_order_statuses


def _transport_security_settings() -> TransportSecuritySettings:
    allowed_hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    allowed_origins = [
        "http://127.0.0.1:*",
        "http://localhost:*",
        "http://[::1]:*",
    ]
    production_host = os.getenv("VERCEL_PROJECT_PRODUCTION_URL")
    if production_host:
        allowed_hosts.append(production_host)
        allowed_origins.append(f"https://{production_host}")
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
        allowed_origins=allowed_origins,
    )


mcp = FastMCP(
    "Twiggy Genie MCP",
    instructions="Authenticated commerce tools for restaurant discovery, cart management, and order placement.",
    host="127.0.0.1",
    port=8001,
    streamable_http_path="/mcp",
    stateless_http=True,
    transport_security=_transport_security_settings(),
)


def authenticate(ctx: Context) -> tuple[Session, User]:
    db = SessionLocal()
    request = ctx.request_context.request
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        db.close()
        raise PermissionError("Missing or invalid bearer token")
    record = db.scalar(select(AuthToken).where(AuthToken.token_hash == hash_token(token)))
    if record is None:
        db.close()
        raise PermissionError("Invalid bearer token")
    expires = record.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires <= datetime.now(timezone.utc):
        db.close()
        raise PermissionError("Bearer token expired")
    user = db.get(User, record.user_id)
    if user is None:
        db.close()
        raise PermissionError("User not found")
    return db, user


def dish_payload(dish: Dish) -> dict:
    return {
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
    }


@mcp.tool(
    description="Search open restaurants by city, cuisine, available safe dish, price band, and rating."
)
def search_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    dish_name: str | None = None,
    max_eta_minutes: int | None = None,
    vegetarian: bool | None = None,
    price_band: int | None = None,
    rating: float | None = None,
    open_only: bool = True,
    ctx: Context | None = None,
) -> list[dict]:
    db, user = authenticate(ctx)
    try:
        stmt = select(Restaurant)
        if city:
            stmt = stmt.where(Restaurant.city.ilike(city))
        elif user.city:
            stmt = stmt.where(Restaurant.city.ilike(user.city))
        if cuisine:
            stmt = stmt.where(Restaurant.cuisine.ilike(cuisine))
        if price_band is not None:
            stmt = stmt.where(Restaurant.price_band == price_band)
        if rating is not None:
            stmt = stmt.where(Restaurant.rating >= rating)
        if open_only:
            stmt = stmt.where(Restaurant.is_open.is_(True))
        eligible_restaurants = set()
        eta_by_restaurant: dict[str, int] = {}
        travel_by_restaurant: dict[str, int] = {}
        restaurants_by_id = {
            restaurant.id: restaurant
            for restaurant in db.scalars(select(Restaurant)).all()
        }
        dish_terms = dish_name.lower().split() if dish_name else []
        for dish in db.scalars(select(Dish)).all():
            if vegetarian and dish.veg_type != "veg":
                continue
            if dish_terms and not all(term in dish.name.lower() for term in dish_terms):
                continue
            try:
                validate_dish_for_user(dish, user)
            except CommerceError:
                continue
            restaurant = restaurants_by_id.get(dish.restaurant_id)
            if restaurant is None:
                continue
            if dish.restaurant_id not in travel_by_restaurant:
                eta = calculate_dish_eta(db, restaurant, dish, user)
                travel_by_restaurant[dish.restaurant_id] = eta - dish.prep_minutes
            eta = dish.prep_minutes + travel_by_restaurant[dish.restaurant_id]
            if max_eta_minutes is not None and eta > max_eta_minutes:
                continue
            eligible_restaurants.add(dish.restaurant_id)
            eta_by_restaurant[dish.restaurant_id] = min(
                eta,
                eta_by_restaurant.get(dish.restaurant_id, eta),
            )
        stmt = stmt.where(Restaurant.id.in_(eligible_restaurants))
        rows = db.scalars(stmt.order_by(Restaurant.rating.desc(), Restaurant.id)).all()
        return [
            {
                "id": row.id,
                "name": row.name,
                "city": row.city,
                "cuisine": row.cuisine,
                "rating": row.rating,
                "is_open": row.is_open,
                "price_band": row.price_band,
                "description": row.description,
                "eta_minutes": eta_by_restaurant.get(row.id),
            }
            for row in rows
        ]
    finally:
        db.close()


@mcp.tool(
    description="Get a restaurant menu, restricted to the authenticated user's diet and allergens."
)
def get_menu(
    restaurant_id: str,
    max_price: int | None = None,
    spice_level: int | None = None,
    max_spice_level: int | None = None,
    min_spice_level: int | None = None,
    max_eta_minutes: int | None = None,
    ctx: Context | None = None,
) -> dict:
    db, user = authenticate(ctx)
    try:
        restaurant = db.get(Restaurant, restaurant_id)
        if restaurant is None:
            return {"error": "Restaurant not found", "items": []}
        stmt = select(Dish).where(Dish.restaurant_id == restaurant_id)
        if max_price is not None:
            stmt = stmt.where(Dish.price <= max_price)
        if spice_level is not None:
            stmt = stmt.where(Dish.spice_level == spice_level)
        if max_spice_level is not None:
            stmt = stmt.where(Dish.spice_level <= max_spice_level)
        if min_spice_level is not None:
            stmt = stmt.where(Dish.spice_level >= min_spice_level)
        result = []
        for dish in db.scalars(stmt.order_by(Dish.price, Dish.id)).all():
            try:
                validate_dish_for_user(dish, user)
                eta_minutes = calculate_dish_eta(db, restaurant, dish, user)
                if max_eta_minutes is not None and eta_minutes > max_eta_minutes:
                    continue
                result.append({**dish_payload(dish), "eta_minutes": eta_minutes})
            except CommerceError:
                continue
        return {"restaurant_id": restaurant_id, "items": result}
    finally:
        db.close()


@mcp.tool(
    description="Add a dish and quantity to the authenticated user's cart."
)
def add_to_cart(
    dish_id: str,
    quantity: int = 1,
    replace_existing: bool = False,
    ctx: Context | None = None,
) -> dict:
    if quantity < 0 or quantity > 100:
        raise ValueError("quantity must be between 0 and 100")
    db, user = authenticate(ctx)
    try:
        dish = db.get(Dish, dish_id)
        if dish is None:
            return {"error": "Dish not found"}
        if quantity > 0:
            validate_dish_for_user(dish, user)
        cart = get_cart(db, user)
        existing_items = db.scalars(select(CartItem).where(CartItem.cart_id == cart.id)).all()
        for item in existing_items:
            existing_dish = db.get(Dish, item.dish_id)
            if existing_dish and existing_dish.restaurant_id != dish.restaurant_id:
                raise CommerceError("Cart can contain dishes from only one restaurant", 409)
        item = next((row for row in existing_items if row.dish_id == dish_id), None)
        if item and quantity == 0:
            db.delete(item)
        elif item and replace_existing:
            item.quantity = quantity
        elif item:
            item.quantity = min(item.quantity + quantity, 100)
        elif quantity == 0:
            return {"success": True, "message": "Dish was not in the cart"}
        else:
            db.add(CartItem(cart_id=cart.id, dish_id=dish_id, quantity=quantity))
        db.flush()
        total = cart_payload(db, user)["total"]
        if quantity > 0 and user.budget is not None and total > user.budget:
            db.rollback()
            raise CommerceError(f"Cart total exceeds your budget of ₹{int(user.budget)}", 422)
        db.commit()
        return {
            "success": True,
            "cart_total": total,
            "dish_id": dish_id,
            "quantity": quantity,
            "cart": cart_payload(db, user),
        }
    except CommerceError as exc:
        raise ValueError(exc.detail)
    finally:
        db.close()


@mcp.tool(description="View the authenticated user's current cart, totals, and ETA.")
def view_cart(ctx: Context | None = None) -> dict:
    db, user = authenticate(ctx)
    try:
        return cart_payload(db, user)
    finally:
        db.close()


@mcp.tool(
    description="Validate the cart and create an expiring confirmation ID before any order is placed."
)
def preview_order(ctx: Context | None = None) -> dict:
    db, user = authenticate(ctx)
    try:
        preview = create_preview(db, user)
        if user.budget is not None and preview["total"] > user.budget:
            raise CommerceError(f"Order total exceeds your budget of ₹{int(user.budget)}", 422)
        return preview
    except CommerceError as exc:
        raise ValueError(exc.detail)
    finally:
        db.close()


@mcp.tool(
    description="Place an order only with a valid, unexpired, unused confirmation ID from preview_order."
)
def place_order(
    confirmation_id: str,
    ctx: Context | None = None,
) -> dict:
    db, user = authenticate(ctx)
    try:
        order = place_confirmed_order(db, user, confirmation_id)
        items = db.scalars(select(OrderItem).where(OrderItem.order_id == order.id)).all()
        return {
            "id": order.id,
            "status": order.status,
            "restaurant_id": order.restaurant_id,
            "total": order.total,
            "eta_minutes": order.eta_minutes,
            "items": [
                {"dish_id": item.dish_id, "name": item.name, "quantity": item.quantity}
                for item in items
            ],
        }
    except CommerceError as exc:
        raise ValueError(exc.detail)
    finally:
        db.close()


@mcp.tool(description="Track an order owned by the authenticated user.")
def track_order(order_id: str, ctx: Context | None = None) -> dict:
    db, user = authenticate(ctx)
    try:
        order = db.get(Order, order_id)
        if order is None:
            return {"error": "Order not found"}
        if order.user_id != user.id:
            raise ValueError("Order belongs to another user")
        advance_order_statuses(db)
        db.refresh(order)
        items = db.scalars(select(OrderItem).where(OrderItem.order_id == order.id)).all()
        return {
            "id": order.id,
            "status": order.status,
            "restaurant_id": order.restaurant_id,
            "total": order.total,
            "eta_minutes": order.eta_minutes,
            "items": [{"dish_id": item.dish_id, "name": item.name, "quantity": item.quantity} for item in items],
        }
    finally:
        db.close()


@mcp.tool(description="Cancel an order owned by the authenticated user if it is still cancellable.")
def cancel_order(order_id: str, ctx: Context | None = None) -> dict:
    db, user = authenticate(ctx)
    try:
        order = db.get(Order, order_id)
        if order is None:
            return {"error": "Order not found"}
        if order.user_id != user.id:
            raise ValueError("Order belongs to another user")
        if order.status not in {"PLACED", "ACCEPTED", "PREPARING"}:
            raise ValueError("Order can no longer be cancelled")
        order.status = "CANCELLED"
        db.commit()
        return {"id": order.id, "status": order.status}
    finally:
        db.close()


app = mcp.streamable_http_app()


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
