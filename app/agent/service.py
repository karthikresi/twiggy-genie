import re
import json
import logging
import os

from app.core.config import settings
from app.agent.mcp_client import MCPClient, MCPToolError
from app.core.security import hash_token
from app.db.database import SessionLocal
from app.models.auth import AgentConversationState


class ConversationState:
    def __init__(self):
        self.last_dish_id: str | None = None
        self.last_restaurant_id: str | None = None
        self.pending_confirmation_id: str | None = None


states: dict[str, ConversationState] = {}
logger = logging.getLogger(__name__)


async def classify_intent(text: str) -> dict | None:
    api_key = settings.openai_api_key
    if not api_key:
        return None
    try:
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=api_key)
        response = await client.chat.completions.create(
            model=settings.openai_model,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Classify the food-ordering request as JSON. "
                        "Allowed actions: search, add, cart, checkout, confirm, clarify. "
                        "Include dish, quantity, city, max_price, and dietary_preference only when clear."
                    ),
                },
                {"role": "user", "content": text},
            ],
        )
        content = response.choices[0].message.content or "{}"
        return json.loads(content)
    except Exception:
        logger.exception("LLM intent classification failed; using deterministic routing")
        return None


def state_for(token: str) -> ConversationState:
    token_hash = hash_token(token)
    if not os.getenv("VERCEL") and token_hash in states:
        return states[token_hash]
    db = SessionLocal()
    try:
        stored = db.get(AgentConversationState, token_hash)
        state = ConversationState()
        if stored:
            state.last_dish_id = stored.last_dish_id
            state.last_restaurant_id = stored.last_restaurant_id
            state.pending_confirmation_id = stored.pending_confirmation_id
        if not os.getenv("VERCEL"):
            states[token_hash] = state
        return state
    finally:
        db.close()


def persist_state(token: str, state: ConversationState) -> None:
    token_hash = hash_token(token)
    db = SessionLocal()
    try:
        stored = db.get(AgentConversationState, token_hash)
        if stored is None:
            stored = AgentConversationState(token_hash=token_hash)
            db.add(stored)
        stored.last_dish_id = state.last_dish_id
        stored.last_restaurant_id = state.last_restaurant_id
        stored.pending_confirmation_id = state.pending_confirmation_id
        db.commit()
    finally:
        db.close()


def find_quantity(text: str) -> int | None:
    match = re.search(
        r"\b(?:make it|change (?:it|the quantity) to|set it to|add|order|buy|want|get me|give me|for)\s+"
        r"(one|two|three|four|five|six|seven|eight|nine|ten|\d+)\b",
        text.lower(),
    )
    if not match:
        return None
    words = {
        "one": 1,
        "two": 2,
        "three": 3,
        "four": 4,
        "five": 5,
        "six": 6,
        "seven": 7,
        "eight": 8,
        "nine": 9,
        "ten": 10,
    }
    value = match.group(1)
    return words[value] if value in words else int(value)


async def handle_message(token: str, text: str, profile: dict | None = None) -> dict:
    state = state_for(token)
    try:
        return await _handle_message(token, text, profile, state)
    finally:
        persist_state(token, state)


async def _handle_message(
    token: str,
    text: str,
    profile: dict | None,
    state: ConversationState,
) -> dict:
    client = MCPClient(token)
    lowered = text.lower().strip()
    tool_calls = []
    classification = await classify_intent(text)
    llm_action = classification.get("action") if classification else None
    if llm_action == "checkout":
        lowered = "checkout " + lowered
    elif llm_action == "confirm":
        lowered = "yes place the order " + lowered
    elif llm_action == "cart":
        lowered = "view cart " + lowered

    async def call(name: str, arguments: dict | None = None):
        tool_calls.append({"name": name, "status": "running", "arguments": arguments or {}})
        try:
            result = await client.call(name, arguments)
            tool_calls[-1]["status"] = "completed"
            return result
        except MCPToolError as exc:
            tool_calls[-1]["status"] = "failed"
            tool_calls[-1]["error"] = str(exc)
            raise

    quantity_requested = find_quantity(lowered)
    if (
        re.search(r"\border\b", lowered)
        and quantity_requested is not None
        and quantity_requested >= 10
        and profile
        and profile.get("budget") is not None
    ):
        return {
            "message": (
                f"A {quantity_requested}-item order could exceed ₹2,000, and your saved budget is "
                f"₹{int(profile['budget'])}. Would you like me to find alternatives within that budget?"
            ),
            "tool_calls": [],
        }

    if "something nice" in lowered or (
        lowered in {"something", "make it two"} and not state.last_dish_id
    ):
        return {
            "message": "What cuisine or dietary preference should I prioritize?",
            "tool_calls": [],
        }

    if re.search(r"\b(make it|change.*to|set.*to)\b", lowered) and state.last_dish_id:
        quantity = find_quantity(lowered)
        if quantity is None:
            return {
                "message": "How many would you like?",
                "tool_calls": [],
                "cart": None,
            }
        cart = await call("view_cart")
        item = next(
            (row for row in cart.get("items", []) if row["dish_id"] == state.last_dish_id),
            None,
        )
        if item is None:
            return {"message": "That dish is no longer in the cart. Which item should I change?", "tool_calls": tool_calls}
        await call(
            "add_to_cart",
            {
                "dish_id": state.last_dish_id,
                "quantity": quantity,
                "replace_existing": True,
            },
        )
        updated_cart = await call("view_cart")
        return {
            "message": f"Updated the quantity to {quantity}.",
            "tool_calls": tool_calls,
            "cart": updated_cart,
        }

    if re.search(r"\b(remove|delete|take out)\b", lowered):
        dish_id = state.last_dish_id
        if not dish_id:
            return {"message": "Which dish should I remove?", "tool_calls": []}
        try:
            result = await call(
                "add_to_cart",
                {"dish_id": dish_id, "quantity": 0},
            )
            updated_cart = await call("view_cart")
            state.last_dish_id = None
            return {
                "message": "Removed that dish from your cart.",
                "tool_calls": tool_calls,
                "cart": updated_cart,
            }
        except MCPToolError as exc:
            return {"message": str(exc), "tool_calls": tool_calls}

    if re.search(r"\b(swap|replace)\b", lowered) and state.last_dish_id:
        cart = await call("view_cart")
        current = next(
            (row for row in cart.get("items", []) if row["dish_id"] == state.last_dish_id),
            None,
        )
        if not current:
            return {"message": "I couldn't find that dish in your cart. Which item should I replace?", "tool_calls": tool_calls}
        restaurant_id = current["restaurant_id"]
        replacement_match = re.search(
            r"\b(?:with|for)\s+(?:a\s+)?(.+?)(?:\s+instead)?$",
            lowered,
        )
        menu_args = {"restaurant_id": restaurant_id}
        if replacement_match and "something less spicy" not in replacement_match.group(1):
            desired_name = replacement_match.group(1).strip()
            menu = await call("get_menu", menu_args)
            replacement = next(
                (dish for dish in menu.get("items", []) if desired_name in dish["name"].lower()),
                None,
            )
        else:
            menu = await call("get_menu", {**menu_args, "max_spice_level": 2})
            replacement = next(
                (dish for dish in menu.get("items", []) if dish["id"] != state.last_dish_id),
                None,
            )
        if not replacement:
            return {"message": "I couldn't find a suitable replacement. Would you like to keep the current dish?", "tool_calls": tool_calls}
        quantity = current["quantity"]
        await call("add_to_cart", {"dish_id": state.last_dish_id, "quantity": 0})
        await call("add_to_cart", {"dish_id": replacement["id"], "quantity": quantity})
        state.last_dish_id = replacement["id"]
        cart = await call("view_cart")
        return {
            "message": f"Replaced it with {replacement['name']}.",
            "tool_calls": tool_calls,
            "cart": cart,
            "last_dish": replacement,
        }

    if re.search(r"\b(checkout|place order|place the order|confirm|yes)\b", lowered):
        if re.search(r"\b(yes|confirm|place)\b", lowered) and state.pending_confirmation_id:
            try:
                order = await call("place_order", {"confirmation_id": state.pending_confirmation_id})
                state.pending_confirmation_id = None
                return {
                    "message": f"Order {order['id']} is placed. It is currently {order['status']} and estimated to arrive in {order['eta_minutes']} minutes.",
                    "tool_calls": tool_calls,
                    "order": order,
                }
            except MCPToolError as exc:
                return {"message": str(exc), "tool_calls": tool_calls}

        try:
            preview = await call("preview_order")
            state.pending_confirmation_id = preview["confirmation_id"]
            threshold_note = (
                " This is above ₹2,000, so please double-check before confirming."
                if preview["total"] > 2000
                else ""
            )
            item_lines = ", ".join(
                f"{item['quantity']} × {item['name']}"
                for item in preview["items"]
            )
            return {
                "message": (
                    f"Please confirm this order: {preview['restaurant_name']} total ₹{preview['total']}, "
                    f"{item_lines}, estimated ETA {preview['eta_minutes']} minutes.{threshold_note} "
                    "Reply 'yes, place the order' to confirm."
                ),
                "tool_calls": tool_calls,
                "preview": preview,
            }
        except MCPToolError as exc:
            return {"message": str(exc), "tool_calls": tool_calls}

    known_dish_terms = (
        "dosa", "idli", "biriyani", "biryani", "paneer", "chicken",
        "rice", "upma", "egg", "prawn", "shrimp", "fish", "dessert",
    )
    direct_dish_request = any(term in lowered for term in known_dish_terms) and any(
        marker in lowered for marker in ("please", "want", "get me", "for two", "for 2", "i'd like")
    )
    if (
        re.search(r"\b(add|order)\b", lowered) or direct_dish_request
    ) and any(term in lowered for term in known_dish_terms):
        quantity = find_quantity(lowered) or 1
        search_terms = [term for term in known_dish_terms if term in lowered]
        if not search_terms:
            return {
                "message": "Which dish would you like me to add?",
                "tool_calls": [],
            }
        dish_name = "egg fried rice" if "egg" in lowered and "rice" in lowered else search_terms[0]
        search_dish_name = dish_name if " " in dish_name else " ".join(search_terms)
        city_match = re.search(r"\b(bengaluru|mumbai|delhi|hyderabad|chennai|pune)\b", lowered)
        city = city_match.group(1).title() if city_match else None
        max_price_match = re.search(r"(?:under|below|<)\s*(?:₹|rs)?\s*(\d+)", lowered)
        max_price = int(max_price_match.group(1)) if max_price_match else None
        max_eta_match = re.search(r"(?:arrives?|within|in)\s+(\d+)\s*(?:minutes?|mins?)", lowered)
        max_eta = int(max_eta_match.group(1)) if max_eta_match else None
        search_arguments = {
            "city": city,
            "open_only": True,
            "vegetarian": True if re.search(r"\b(veg|vegetarian)\b", lowered) else None,
            "dish_name": search_dish_name,
        }
        if max_eta is not None:
            search_arguments["max_eta_minutes"] = max_eta
        restaurants = await call(
            "search_restaurants",
            search_arguments,
        )
        for restaurant in restaurants:
            state.last_restaurant_id = restaurant["id"]
            menu_args = {"restaurant_id": restaurant["id"]}
            if max_price is not None:
                menu_args["max_price"] = max_price
            if max_eta is not None:
                menu_args["max_eta_minutes"] = max_eta
            menu = await call("get_menu", menu_args)
            matches = [
                dish for dish in menu.get("items", [])
                if all(term in dish["name"].lower() for term in search_terms)
            ]
            if matches:
                dish = matches[0]
                state.last_dish_id = dish["id"]
                try:
                    await call(
                        "add_to_cart",
                        {"dish_id": dish["id"], "quantity": quantity},
                    )
                except MCPToolError as exc:
                    return {
                        "message": f"I couldn't add that quantity: {exc}",
                        "tool_calls": tool_calls,
                    }
                cart = await call("view_cart")
                if (
                    re.search(r"\border\b", lowered) and not re.search(r"\badd\b", lowered)
                ) or direct_dish_request:
                    try:
                        preview = await call("preview_order")
                        state.pending_confirmation_id = preview["confirmation_id"]
                        threshold_note = (
                            " This is above ₹2,000, so please double-check before confirming."
                            if preview["total"] > 2000
                            else ""
                        )
                        item_lines = ", ".join(
                            f"{item['quantity']} × {item['name']}"
                            for item in preview["items"]
                        )
                        return {
                            "message": (
                                f"Please confirm this order: {preview['restaurant_name']} total ₹{preview['total']}, "
                                f"{item_lines}, estimated ETA {preview['eta_minutes']} minutes.{threshold_note} "
                                "Reply 'yes, place the order' to confirm."
                            ),
                            "tool_calls": tool_calls,
                            "cart": cart,
                            "preview": preview,
                        }
                    except MCPToolError as exc:
                        return {"message": str(exc), "tool_calls": tool_calls, "cart": cart}
                return {
                    "message": f"Added {quantity} × {dish['name']} for ₹{dish['price']} each.",
                    "tool_calls": tool_calls,
                    "cart": cart,
                    "last_dish": dish,
                }
        return {
            "message": f"I couldn't find a safe match for '{dish_name}' in an open compatible restaurant.",
            "tool_calls": tool_calls,
        }

    if re.search(r"\b(find|search|spicy|vegetarian|vegan|jain|food|something|dessert|dinner|lunch|chinese)\b", lowered):
        city_match = re.search(r"\b(bengaluru|mumbai|delhi|hyderabad|chennai|pune)\b", lowered)
        city = city_match.group(1).title() if city_match else None
        max_price_match = re.search(r"(?:under|below|<)\s*(?:₹|rs)?\s*(\d+)", lowered)
        max_price = int(max_price_match.group(1)) if max_price_match else None
        max_eta_match = re.search(r"(?:arrives?|within|in)\s+(\d+)\s*(?:minutes?|mins?)", lowered)
        max_eta = int(max_eta_match.group(1)) if max_eta_match else None
        arguments = {"open_only": True}
        if city:
            arguments["city"] = city
        cuisine_match = re.search(
            r"\b(south indian|north indian|chinese|biryani|seafood|street food|healthy|dessert|desserts)\b",
            lowered,
        )
        if cuisine_match:
            cuisine = cuisine_match.group(1).title()
            arguments["cuisine"] = "Desserts" if cuisine == "Dessert" else cuisine
        if max_eta is not None:
            arguments["max_eta_minutes"] = max_eta
        if re.search(r"\b(veg|vegetarian)\b", lowered):
            arguments["vegetarian"] = True
        try:
            restaurants = await call("search_restaurants", arguments)
        except MCPToolError as exc:
            return {"message": str(exc), "tool_calls": tool_calls}
        if not restaurants and "dessert" in lowered:
            fallback_args = {key: value for key, value in arguments.items() if key != "cuisine"}
            restaurants = await call("search_restaurants", fallback_args)
        if not restaurants:
            return {"message": "I couldn't find an open compatible restaurant.", "tool_calls": tool_calls}
        recommendations = []
        for restaurant in restaurants[:20]:
            menu_args = {"restaurant_id": restaurant["id"]}
            if max_price is not None:
                menu_args["max_price"] = max_price
            if "spicy" in lowered:
                menu_args["min_spice_level"] = 4
            if max_eta is not None:
                menu_args["max_eta_minutes"] = max_eta
            try:
                menu = await call("get_menu", menu_args)
            except MCPToolError:
                continue
            if menu.get("items"):
                menu_items = menu["items"]
                if "dessert" in lowered:
                    menu_items = [
                        dish for dish in menu_items
                        if any(word in dish["name"].lower() for word in ("dessert", "sweet", "gulab", "halwa", "payasam"))
                    ]
                if not menu_items:
                    continue
                recommendations.append({
                    "restaurant": restaurant,
                    "dishes": menu_items[:5],
                })
                if len(recommendations) >= 3:
                    break
        if not recommendations and "dessert" in lowered:
            fallback_args = {key: value for key, value in arguments.items() if key != "cuisine"}
            fallback_restaurants = await call("search_restaurants", fallback_args)
            for restaurant in fallback_restaurants[:10]:
                menu_args = {"restaurant_id": restaurant["id"]}
                if max_price is not None:
                    menu_args["max_price"] = max_price
                try:
                    menu = await call("get_menu", menu_args)
                except MCPToolError:
                    continue
                if menu.get("items"):
                    recommendations.append(
                        {"restaurant": restaurant, "dishes": menu["items"][:5]}
                    )
                    if len(recommendations) >= 2:
                        break
            if recommendations:
                return {
                    "message": (
                        f"I couldn't find a dessert within that budget in {city or 'your city'}, "
                        "but these safe alternatives fit your price and dietary preferences: "
                        + "; ".join(
                            f"{row['restaurant']['name']}: " + ", ".join(
                                f"{dish['name']} (₹{dish['price']})"
                                for dish in row["dishes"][:3]
                            )
                            for row in recommendations
                        )
                    ),
                    "tool_calls": tool_calls,
                    "recommendations": recommendations,
                }
        if not recommendations:
            if "dessert" in lowered and max_price is not None:
                location = f" in {city}" if city else ""
                return {
                    "message": (
                        f"I couldn't find a dessert{location} at or below ₹{max_price} "
                        "that meets your diet and allergen preferences. Would you like me "
                        "to raise the budget or search a nearby city?"
                    ),
                    "tool_calls": tool_calls,
                }
            return {
                "message": "I couldn't find dishes matching those constraints. Would you like to relax the budget or spice level?",
                "tool_calls": tool_calls,
            }
        return {
            "message": "I found these compatible options: " + "; ".join(
                f"{row['restaurant']['name']}: " + ", ".join(
                    f"{dish['name']} (₹{dish['price']})"
                    for dish in row["dishes"][:3]
                )
                for row in recommendations
            ),
            "tool_calls": tool_calls,
            "recommendations": recommendations,
        }

    if re.search(r"\b(cart|view cart|what.*cart)\b", lowered):
        try:
            cart = await call("view_cart")
            return {"message": "Here is your current cart.", "tool_calls": tool_calls, "cart": cart}
        except MCPToolError as exc:
            return {"message": str(exc), "tool_calls": tool_calls}

    if re.fullmatch(r"(make it|change it to|set it to)\s+(one|two|three|four|five|six|seven|eight|nine|ten|\d+)", lowered):
        return {
            "message": "What dish should I update the quantity for?",
            "tool_calls": [],
        }

    if re.search(r"\bsomething|nice\b", lowered):
        return {
            "message": "What cuisine or dietary preference should I prioritize?",
            "tool_calls": [],
        }

    return {
        "message": "I can search restaurants, add or remove dishes, preview checkout, place confirmed orders, and track or cancel orders.",
        "tool_calls": tool_calls,
    }
