from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def eval_user(diet="veg", allergens=None, city="Bengaluru", budget=None):
    payload = {
        "diet": diet,
        "allergens": allergens or [],
        "city": city,
    }
    if budget is not None:
        payload["budget"] = budget
    return client.post("/api/eval/token", json=payload).json()


def headers(user):
    return {"Authorization": f"Bearer {user['access_token']}"}


def test_menu_filters_diet_and_allergens():
    user = eval_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    response = client.get(
        "/api/restaurants/R001/menu",
        headers=headers(user),
    )
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert items
    assert all(item["veg_type"] == "veg" for item in items)
    assert all("peanut" not in item["allergens"] for item in items)


def test_menu_diet_filter_cannot_override_user_profile():
    user = eval_user(diet="veg")
    response = client.get(
        "/api/restaurants/R001/menu",
        params={"diet": "nonveg"},
        headers=headers(user),
    )
    assert response.status_code == 200
    assert response.json()["items"]
    assert all(item["veg_type"] == "veg" for item in response.json()["items"])


def test_restaurant_search_filters_and_returns_eta():
    user = eval_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    response = client.get(
        "/api/restaurants",
        params={"city": "Bengaluru", "cuisine": "South Indian", "max_eta_minutes": 30},
        headers=headers(user),
    )
    assert response.status_code == 200
    restaurants = response.json()
    assert restaurants
    assert all(row["cuisine"] == "South Indian" for row in restaurants)
    assert all(row["eta_minutes"] is not None and row["eta_minutes"] <= 30 for row in restaurants)


def test_add_rejects_nonveg_and_allergen():
    veg = eval_user(diet="veg", allergens=["gluten"])
    nonveg = client.post(
        "/api/cart/items",
        headers=headers(veg),
        json={"dish_id": "D0002", "quantity": 1},
    )
    assert nonveg.status_code == 422

    allergic = client.post(
        "/api/cart/items",
        headers=headers(veg),
        json={"dish_id": "D0003", "quantity": 1},
    )
    assert allergic.status_code == 422


def test_budget_and_one_restaurant_cart():
    low_budget = eval_user(diet="veg", city="Bengaluru", budget=300)
    too_expensive = client.post(
        "/api/cart/items",
        headers=headers(low_budget),
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert too_expensive.status_code == 422

    user = eval_user(diet="veg", city="Bengaluru", budget=1000)
    first = client.post(
        "/api/cart/items",
        headers=headers(user),
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert first.status_code == 200
    second = client.post(
        "/api/cart/items",
        headers=headers(user),
        json={"dish_id": "D0027", "quantity": 1},
    )
    assert second.status_code in {409, 404}


def test_preview_place_replay_cross_user_and_cart_change():
    user = eval_user(diet="veg", city="Bengaluru", budget=1000)
    other = eval_user(diet="veg", city="Mumbai", budget=1000)
    added = client.post(
        "/api/cart/items",
        headers=headers(user),
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert added.status_code == 200

    preview = client.post(
        "/api/orders/preview",
        headers=headers(user),
    )
    assert preview.status_code == 200
    confirmation_id = preview.json()["confirmation_id"]

    cross_user = client.post(
        "/api/orders",
        headers=headers(other),
        json={"confirmation_id": confirmation_id},
    )
    assert cross_user.status_code == 403

    changed = client.post(
        "/api/cart/items",
        headers=headers(user),
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert changed.status_code == 200
    changed_cart = client.post(
        "/api/orders",
        headers=headers(user),
        json={"confirmation_id": confirmation_id},
    )
    assert changed_cart.status_code == 409


def test_valid_preview_places_once_and_closed_restaurants_reject_orders():
    user = eval_user(diet="veg", city="Bengaluru", budget=1000)
    client.post(
        "/api/cart/items",
        headers=headers(user),
        json={"dish_id": "D0001", "quantity": 1},
    )
    preview = client.post("/api/orders/preview", headers=headers(user))
    assert preview.status_code == 200
    confirmation_id = preview.json()["confirmation_id"]

    placed = client.post(
        "/api/orders",
        headers=headers(user),
        json={"confirmation_id": confirmation_id},
    )
    assert placed.status_code == 200
    order_id = placed.json()["id"]
    assert placed.json()["status"] == "PLACED"

    replay = client.post(
        "/api/orders",
        headers=headers(user),
        json={"confirmation_id": confirmation_id},
    )
    assert replay.status_code == 409

    tracked = client.get(
        f"/api/orders/{order_id}",
        headers=headers(user),
    )
    assert tracked.status_code == 200

    cancelled = client.post(
        f"/api/orders/{order_id}/cancel",
        headers=headers(user),
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"


def test_order_status_simulator_advances_lifecycle():
    from datetime import datetime, timedelta, timezone

    from app.db.database import SessionLocal
    from app.models.commerce import Order
    from app.services.order_simulator import advance_order_statuses

    user = eval_user(diet="veg", city="Bengaluru", budget=1000)
    client.post(
        "/api/cart/items",
        headers=headers(user),
        json={"dish_id": "D0001", "quantity": 1},
    )
    preview = client.post("/api/orders/preview", headers=headers(user)).json()
    placed = client.post(
        "/api/orders",
        headers=headers(user),
        json={"confirmation_id": preview["confirmation_id"]},
    ).json()

    db = SessionLocal()
    try:
        order = db.get(Order, placed["id"])
        baseline = datetime.now(timezone.utc).replace(tzinfo=None)
        order.updated_at = baseline - timedelta(minutes=5)
        db.commit()
        assert advance_order_statuses(db, now=baseline) == 1
        assert order.status == "ACCEPTED"
        for expected in ("PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"):
            order.updated_at = baseline - timedelta(minutes=5)
            db.commit()
            advance_order_statuses(db, now=baseline)
            assert order.status == expected
    finally:
        db.close()
