"""Server tools for shopping, food, travel and approval-gated payments.

Same shape as the other Ultron tool modules: TOOLS, NAMES, run(name, args, said)
and execute(action, args). Orders and bookings are only approved after the user
says yes to the confirmation the model shows them. Full card numbers are never
stored or sent to a model; a saved card keeps only a label and the last 4 digits.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from ultron import errands

_S = {"type": "string"}
_I = {"type": "integer"}


def _fn(
    name: str,
    desc: str,
    props: dict[str, Any] | None = None,
    required: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {
                "type": "object",
                "properties": props or {},
                **({"required": required} if required else {}),
            },
        },
    }


TOOLS = [
    _fn(
        "find_products",
        "Find products to buy from Amazon, Walmart, Target, Best Buy, eBay, Etsy, "
        "Costco, Home Depot, IKEA, Apple or any store domain. Returns safe search links.",
        {"query": _S, "store": _S, "stores": {"type": "array", "items": _S}},
        ["query"],
    ),
    _fn(
        "find_food",
        "Find food delivery or restaurant table booking links (DoorDash, Uber Eats, "
        "Grubhub, Instacart, OpenTable, Resy, Yelp).",
        {"query": _S, "location": _S, "mode": _S, "party_size": _I},
        ["query"],
    ),
    _fn(
        "search_travel",
        "Find flight, hotel or rental-car search links. kind = flights, hotels or cars.",
        {
            "kind": _S,
            "origin": _S,
            "destination": _S,
            "depart": _S,
            "return_date": _S,
            "travelers": _I,
        },
        ["kind", "destination"],
    ),
    _fn(
        "plan_trip",
        "Plan a trip: nights, dates and search links for flights, hotels and rental cars.",
        {
            "origin": _S,
            "destination": _S,
            "depart": _S,
            "return_date": _S,
            "travelers": _I,
            "interests": {"type": "array", "items": _S},
        },
        ["destination", "depart", "return_date"],
    ),
    _fn(
        "place_order",
        "Prepare a shopping or food order (not paid yet). The user must approve the "
        "payment before it is approved. Returns a confirmation question.",
        {
            "kind": _S,
            "merchant": _S,
            "title": _S,
            "items": {"type": "array", "items": {}},
            "card_id": _S,
            "notes": _S,
        },
        ["kind", "merchant", "title", "items"],
    ),
    _fn(
        "book_table",
        "Prepare a restaurant table booking. The user must approve it first.",
        {
            "restaurant": _S,
            "provider": _S,
            "date": _S,
            "time": _S,
            "party_size": _I,
            "notes": _S,
        },
        ["restaurant", "date", "time", "party_size"],
    ),
    _fn(
        "book_travel",
        "Prepare a flight, hotel or rental-car booking. The user must approve it first.",
        {
            "kind": _S,
            "provider": _S,
            "origin": _S,
            "destination": _S,
            "depart": _S,
            "return_date": _S,
            "travelers": _I,
            "card_id": _S,
            "notes": _S,
        },
        ["kind", "destination"],
    ),
    _fn(
        "save_card",
        "Save a card reference (label, brand and last 4 digits only). Never pass a full "
        "card number, expiry or CVV.",
        {"label": _S, "brand": _S, "last4": _S, "holder": _S},
        ["label", "brand", "last4"],
    ),
    _fn("list_saved_cards", "List saved card references (labels and last 4 digits)."),
    _fn("order_status", "Show one order or booking by id, or list recent ones."),
]

NAMES = {t["function"]["name"] for t in TOOLS}

_WANT_ORDER = re.compile(
    r"\b(order|buy|purchase|checkout|place|book|reserve|table|shop)\b",
    re.I,
)
_WANT_CARD = re.compile(
    r"\b(save|store|add|remember).{0,30}\b(card|visa|mastercard|amex|rupay)\b"
    r"|\b(card|visa|mastercard|amex|rupay)\b.{0,30}\b(save|store|add|remember)\b",
    re.I,
)


def _asked(said: str, pattern: re.Pattern[str]) -> bool:
    return pattern.search(said or "") is not None


def _store() -> errands.ErrandStore:
    return errands.ErrandStore()


def _error(exc: Exception) -> str:
    return f"The order tools couldn't do that: {exc}"


def _amount_cents(args: dict[str, Any]) -> int | None:
    raw = args.get("amount_cents")
    if raw in (None, ""):
        return None
    try:
        cents = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("amount_cents must be a whole number.") from exc
    if cents < 0:
        raise ValueError("amount_cents cannot be negative.")
    return cents


_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _valid_date(value: str) -> bool:
    if not _DATE_RE.fullmatch(value):
        return False
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return False
    return True


def _party_size(value: Any) -> int:
    raw = 2 if value in (None, "") else value
    try:
        people = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("party_size must be a whole number.") from exc
    if people < 1 or people > 50:
        raise ValueError("party_size must be between 1 and 50.")
    return people


def _travelers(value: Any) -> int:
    raw = 1 if value in (None, "") else value
    try:
        people = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("travelers must be a whole number.") from exc
    return max(1, min(people, 30))


def _money(record: dict[str, Any]) -> str:
    cents = record.get("amount_cents")
    if isinstance(cents, int):
        return f" for {record.get('currency', 'USD')} {cents / 100:.2f}"
    return ""


def _summary(args: dict[str, Any]) -> str:
    items = args.get("items")
    if isinstance(items, list):
        parts = []
        for item in items[:6]:
            if isinstance(item, dict):
                name = str(item.get("name") or item.get("title") or "").strip()
                qty = item.get("quantity") or item.get("qty")
                price = item.get("price")
                text = name or ", ".join(f"{k}={v}" for k, v in item.items())
                if qty:
                    text = f"{qty}x {text}"
                if price not in (None, ""):
                    text = f"{text} ({price})"
                parts.append(text)
            else:
                parts.append(str(item))
        return "; ".join(p for p in parts if p)[:400]
    return str(items or "")[:400]


def _card_text(store: errands.ErrandStore, record: dict[str, Any]) -> str:
    card = store.get_card(record.get("card_id") or "")
    if card:
        return (
            f"Saved card: {card['brand']} {card['label']} ending {card['last4']}. "
            "Your full card number is never stored here."
        )
    return (
        "No saved card is attached. Add a card reference first, or use the card "
        "already saved in the Ultron browser."
    )


def run(name: str, args: dict[str, Any], said: str) -> Any:
    try:
        return _run(name, args, said)
    except Exception as exc:  # noqa: BLE001 - report it, never crash the server
        return _error(exc)


def _run(name: str, args: dict[str, Any], said: str) -> Any:
    if name == "find_products":
        stores = args.get("stores") if isinstance(args.get("stores"), list) else None
        return errands.find_products(
            str(args.get("query") or ""),
            store=str(args.get("store") or ""),
            stores=stores,
        )

    if name == "find_food":
        return errands.find_food(
            str(args.get("query") or ""),
            location=str(args.get("location") or ""),
            mode=str(args.get("mode") or "delivery"),
            party_size=args.get("party_size") or 2,
        )

    if name == "search_travel":
        return errands.search_travel(
            kind=str(args.get("kind") or ""),
            origin=str(args.get("origin") or ""),
            destination=str(args.get("destination") or ""),
            depart=str(args.get("depart") or ""),
            return_date=str(args.get("return_date") or ""),
            travelers=args.get("travelers") or 1,
        )

    if name == "save_card":
        if not _asked(said, _WANT_CARD):
            return "Only save a card when the user asks you to save one."
        store = _store()
        try:
            return {
                "saved_card": store.save_card(
                    label=str(args.get("label") or ""),
                    brand=str(args.get("brand") or ""),
                    last4=str(args.get("last4") or ""),
                    holder=str(args.get("holder") or ""),
                )
            }
        finally:
            store.close()

    if name == "list_saved_cards":
        store = _store()
        try:
            return {"cards": store.list_cards()}
        finally:
            store.close()

    if name == "order_status":
        store = _store()
        try:
            order_id = str(args.get("order_id") or "").strip()
            if order_id:
                record = store.get(order_id)
                return {"order": record} if record else "I found no order with that id."
            return {"orders": store.list_drafts()}
        finally:
            store.close()

    if name == "plan_trip":
        interests = args.get("interests")
        return errands.plan_trip(
            origin=str(args.get("origin") or ""),
            destination=str(args.get("destination") or ""),
            depart=str(args.get("depart") or ""),
            return_date=str(args.get("return_date") or ""),
            travelers=args.get("travelers") or 1,
            interests=interests if isinstance(interests, list) else None,
        )

    if name == "place_order":
        if not _asked(said, _WANT_ORDER):
            return "Only place an order when the user asks for one."
        kind = str(args.get("kind") or "shopping").strip().lower()
        items = args.get("items")
        if not isinstance(items, list) or not items:
            return "I need at least one item to order."
        merchant = str(args.get("merchant") or "").strip()
        title = str(args.get("title") or "").strip() or _summary(args)
        if not merchant:
            return "I need the store or merchant name."
        store = _store()
        try:
            record = store.create_draft(
                kind,
                title,
                merchant,
                {
                    "items": items,
                    "summary": _summary(args),
                    "notes": str(args.get("notes") or "")[:500],
                },
                amount_cents=_amount_cents(args),
                currency=str(args.get("currency") or "USD"),
                card_id=str(args.get("card_id") or ""),
            )
            card_line = _card_text(store, record)
            return {
                "confirm": (
                    f"Ready to place order {record['id']} at {record['merchant']}: "
                    f"{record['title']}{_money(record)}. {card_line} "
                    "Say yes to approve this payment, or no to cancel."
                ),
                "action": "approve_payment",
                "args": {"order_id": record["id"]},
            }
        finally:
            store.close()

    if name == "book_table":
        if not _asked(said, _WANT_ORDER):
            return "Only book a table when the user asks for one."
        restaurant = str(args.get("restaurant") or "").strip()
        if not restaurant:
            return "I need the restaurant name."
        date = str(args.get("date") or "").strip()
        time_text = str(args.get("time") or "").strip()
        if not date or not time_text:
            return "A table booking needs a date and a time."
        if not _valid_date(date):
            return "The table date must be YYYY-MM-DD."
        time_match = re.fullmatch(r"(\d{1,2}):(\d{2})(?:\s?([APap][Mm]))?", time_text)
        if not time_match:
            return "The table time must be like 19:30 or 7:30 PM."
        hour, minute = int(time_match.group(1)), int(time_match.group(2))
        ampm = time_match.group(3)
        if minute > 59 or (ampm and not 1 <= hour <= 12) or (not ampm and hour > 23):
            return "The table time must be like 19:30 or 7:30 PM."
        try:
            people = _party_size(args.get("party_size"))
        except ValueError as exc:
            return str(exc)
        store = _store()
        try:
            record = store.create_draft(
                "restaurant",
                f"Table for {people} on {date} at {time_text}",
                restaurant,
                {
                    "provider": str(args.get("provider") or ""),
                    "date": date,
                    "time": time_text,
                    "party_size": people,
                    "notes": str(args.get("notes") or "")[:500],
                },
            )
            return {
                "confirm": (
                    f"Ready to book {record['title']} at {restaurant}. "
                    "Say yes to approve this booking, or no to cancel."
                ),
                "action": "approve_booking",
                "args": {"order_id": record["id"]},
            }
        finally:
            store.close()

    if name == "book_travel":
        if not _asked(said, _WANT_ORDER):
            return "Only book travel when the user asks for one."
        destination = str(args.get("destination") or "").strip()
        if not destination:
            return "I need a destination for the booking."
        kind = str(args.get("kind") or "travel").strip().lower()
        provider = str(args.get("provider") or "travel provider").strip()
        depart = str(args.get("depart") or "").strip()
        return_date = str(args.get("return_date") or "").strip()
        for value in (depart, return_date):
            if value and not _valid_date(value):
                return "The travel date must be YYYY-MM-DD."
        if depart and return_date and return_date < depart:
            return "return_date must be on or after depart."
        store = _store()
        try:
            record = store.create_draft(
                "travel",
                f"{kind.title()} booking to {destination}",
                provider,
                {
                    "kind": kind,
                    "provider": provider,
                    "origin": str(args.get("origin") or ""),
                    "destination": destination,
                    "depart": depart,
                    "return_date": return_date,
                    "travelers": _travelers(args.get("travelers")),
                    "notes": str(args.get("notes") or "")[:500],
                },
                amount_cents=_amount_cents(args),
                currency=str(args.get("currency") or "USD"),
                card_id=str(args.get("card_id") or ""),
            )
            card_line = _card_text(store, record)
            return {
                "confirm": (
                    f"Ready to book {record['title']} with {provider}{_money(record)}. "
                    f"{card_line} Say yes to approve this booking, or no to cancel."
                ),
                "action": "approve_booking",
                "args": {"order_id": record["id"]},
            }
        finally:
            store.close()

    return f"Unknown tool {name}."


def execute(action: str, args: dict[str, Any]) -> str:
    if action == "approve_payment":
        store = _store()
        try:
            record = store.approve(str(args.get("order_id") or ""))
            card_line = _card_text(store, record)
            return (
                f"Approved. Order {record['id']} at {record['merchant']} "
                f"({record['title']}){_money(record)} is approved for payment. "
                f"{card_line} Complete the payment in the Ultron browser."
            )
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        finally:
            store.close()
    if action == "approve_booking":
        store = _store()
        try:
            record = store.approve(str(args.get("order_id") or ""))
            return (
                f"Approved. Booking {record['id']} ({record['title']}) at "
                f"{record['merchant']} is approved. Complete it in the Ultron browser."
            )
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        finally:
            store.close()
    return f"Unknown action {action}."


__all__ = ["NAMES", "TOOLS", "execute", "run"]
