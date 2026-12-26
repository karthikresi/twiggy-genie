from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.commerce import Order

ORDER_TRANSITIONS = {
    "PLACED": "ACCEPTED",
    "ACCEPTED": "PREPARING",
    "PREPARING": "OUT_FOR_DELIVERY",
    "OUT_FOR_DELIVERY": "DELIVERED",
}


def advance_order_statuses(db: Session, now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is not None:
        now = now.astimezone(timezone.utc).replace(tzinfo=None)
    cutoff = now - timedelta(seconds=settings.order_status_interval_seconds)
    orders = db.scalars(
        select(Order).where(
            Order.status.in_(ORDER_TRANSITIONS),
            Order.updated_at <= cutoff,
        )
    ).all()
    for order in orders:
        order.status = ORDER_TRANSITIONS[order.status]
        order.updated_at = now
    if orders:
        db.commit()
    return len(orders)
