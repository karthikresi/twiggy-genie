import csv
import json
from pathlib import Path

from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.commerce import Dish, Restaurant


def _insert_missing(db: Session, model: type, rows: list[dict]) -> None:
    if not rows:
        return
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        insert = postgresql_insert
    elif dialect == "sqlite":
        insert = sqlite_insert
    else:
        raise RuntimeError(f"Dataset import does not support the {dialect} database dialect")
    statement = insert(model).on_conflict_do_nothing(index_elements=[model.id])
    db.execute(statement, rows)


def _load_json_or_csv(dataset_dir: Path, stem: str) -> list[dict]:
    json_path = dataset_dir / f"{stem}.json"
    csv_path = dataset_dir / f"{stem}.csv"
    if json_path.exists():
        with json_path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    if csv_path.exists():
        with csv_path.open("r", encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))
    raise FileNotFoundError(f"Missing {stem}.json and {stem}.csv in {dataset_dir}")


def import_dataset(db: Session) -> tuple[int, int]:
    dataset_dir = settings.resolved_dataset_dir
    restaurant_rows = _load_json_or_csv(dataset_dir, "restaurants")
    dish_rows = _load_json_or_csv(dataset_dir, "dishes")

    restaurants = [
        {
            "id": str(row["id"]),
            "name": str(row["name"]),
            "city": str(row["city"]),
            "cuisine": str(row["cuisine"]),
            "description": str(row["description"]),
            "latitude": float(row["lat"]),
            "longitude": float(row["lng"]),
            "rating": float(row["rating"]),
            "open_hours": str(row["open_hours"]),
            "is_open": str(row["is_open"]).lower() == "true"
            if isinstance(row["is_open"], str)
            else bool(row["is_open"]),
            "price_band": int(row["price_band"]),
        }
        for row in restaurant_rows
    ]
    dishes = []
    for row in dish_rows:
        if isinstance(row["allergens"], list):
            allergens = row["allergens"]
        else:
            text = str(row.get("allergens", "")).strip()
            allergens = [item.strip() for item in text.split(";") if item.strip()]
        jain = row["jain_friendly"]
        dishes.append({
            "id": str(row["id"]),
            "restaurant_id": str(row["restaurant_id"]),
            "name": str(row["name"]),
            "veg_type": str(row["veg_type"]),
            "jain_friendly": str(jain).lower() == "true" if isinstance(jain, str) else bool(jain),
            "spice_level": int(row["spice_level"]),
            "allergens": json.dumps(allergens),
            "price": int(row["price"]),
            "prep_minutes": int(row["prep_minutes"]),
            "rating": float(row["rating"]),
        })

    _insert_missing(db, Restaurant, restaurants)
    _insert_missing(db, Dish, dishes)
    db.commit()
    return len(restaurant_rows), len(dish_rows)
