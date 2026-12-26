import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.main import app
from app.core.config import settings
from app.db.database import Base, SessionLocal, engine
from app.models.auth import AuthToken
from app.models.commerce import Dish, Restaurant
from app.services.dataset_importer import import_dataset


client = TestClient(app)


@pytest.fixture(autouse=True)
def isolated_database():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        import_dataset(db)
    finally:
        db.close()
    yield
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def test_health_and_dataset_import():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_eval_token_creates_fresh_profile_and_works_for_profile():
    payload = {
        "diet": "jain",
        "allergens": ["Gluten", "gluten"],
        "city": "Delhi",
        "budget": 450,
    }
    response = client.post("/api/eval/token", json=payload)
    assert response.status_code == 200
    body = response.json()
    token = body["access_token"]
    assert body["token"] == token
    assert body["token_type"] == "bearer"
    assert body["user"]["diet"] == "jain"
    assert body["user"]["allergens"] == ["gluten"]

    profile = client.get(
        "/api/profile",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert profile.status_code == 200
    assert profile.json()["city"] == "Delhi"


def test_eval_and_registration_profiles_default_budget_to_500():
    evaluated = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru"},
    )
    assert evaluated.status_code == 200
    assert evaluated.json()["user"]["budget"] == 500

    registered = client.post(
        "/api/auth/register",
        json={
            "email": "default-budget@example.com",
            "password": "strong-pass-123",
            "city": "Bengaluru",
        },
    )
    assert registered.status_code == 200
    assert registered.json()["user"]["budget"] == 500


def test_eval_token_lazily_seeds_dataset_when_database_is_empty():
    db = SessionLocal()
    try:
        db.query(Dish).delete()
        db.query(Restaurant).delete()
        db.commit()
    finally:
        db.close()

    response = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru"},
    )
    assert response.status_code == 200

    db = SessionLocal()
    try:
        assert db.scalar(select(func.count()).select_from(Restaurant)) == 120
        assert db.scalar(select(func.count()).select_from(Dish)) == 3000
    finally:
        db.close()


def test_profile_update_and_address_are_user_scoped():
    first = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"},
    ).json()
    second = client.post(
        "/api/eval/token",
        json={"diet": "nonveg", "allergens": [], "city": "Mumbai"},
    ).json()

    first_headers = {"Authorization": f"Bearer {first['access_token']}"}
    second_headers = {"Authorization": f"Bearer {second['access_token']}"}

    updated = client.patch(
        "/api/profile",
        headers=first_headers,
        json={"diet": "eggetarian", "allergens": ["dairy"], "budget": 600},
    )
    assert updated.status_code == 200
    assert updated.json()["diet"] == "eggetarian"
    assert updated.json()["allergens"] == ["dairy"]

    address = client.post(
        "/api/profile/addresses",
        headers=first_headers,
        json={
            "label": "Home",
            "line1": "12 Main Road",
            "city": "Bengaluru",
            "latitude": 12.9716,
            "longitude": 77.5946,
            "is_default": True,
        },
    )
    assert address.status_code == 200

    second_profile = client.get("/api/profile", headers=second_headers)
    assert second_profile.status_code == 200
    assert second_profile.json()["addresses"] == []


def test_registration_login_and_invalid_token():
    registered = client.post(
        "/api/auth/register",
        json={
            "email": "learner@example.com",
            "password": "strong-pass-123",
            "diet": "veg",
            "allergens": ["soy"],
            "city": "Pune",
        },
    )
    assert registered.status_code == 200

    logged_in = client.post(
        "/api/auth/login",
        json={"email": "learner@example.com", "password": "strong-pass-123"},
    )
    assert logged_in.status_code == 200

    rejected = client.post(
        "/api/auth/login",
        json={"email": "learner@example.com", "password": "wrong-password"},
    )
    assert rejected.status_code == 401

    unauthorized = client.get(
        "/api/profile",
        headers={"Authorization": "Bearer not-a-real-token"},
    )
    assert unauthorized.status_code == 401


def test_original_dataset_ids_and_counts_are_preserved():
    db = SessionLocal()
    try:
        assert db.scalar(select(func.count()).select_from(Restaurant)) == 120
        assert db.scalar(select(func.count()).select_from(Dish)) == 3000
        assert db.get(Restaurant, "R001") is not None
        assert db.get(Restaurant, "R120") is not None
        assert db.get(Dish, "D0001") is not None
        assert db.get(Dish, "D3000") is not None
    finally:
        db.close()


def test_bearer_tokens_are_not_stored_as_plaintext():
    response = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru"},
    )
    token = response.json()["access_token"]

    db = SessionLocal()
    try:
        record = db.scalar(select(AuthToken).where(AuthToken.token_hash != ""))
        assert record is not None
        assert record.token_hash != token
        assert len(record.token_hash) == 64
    finally:
        db.close()


def test_agent_conversation_state_survives_process_cache_reset():
    from app.agent.service import persist_state, state_for, states
    from app.core.security import hash_token

    token = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru"},
    ).json()["token"]
    state = state_for(token)
    state.last_dish_id = "D0001"
    state.last_restaurant_id = "R001"
    state.pending_confirmation_id = "pending-confirmation"
    persist_state(token, state)

    states.pop(hash_token(token))
    restored = state_for(token)
    assert restored.last_dish_id == "D0001"
    assert restored.last_restaurant_id == "R001"
    assert restored.pending_confirmation_id == "pending-confirmation"
