"""Errands: shopping, food, restaurant tables, travel and payments.

The core here builds safe provider links and keeps local drafts. It never
stores a full card number, expiry or CVV: a saved card is a label plus the last
four digits, and the real card stays in the browser or OS wallet. Every order,
booking and payment needs the user's explicit approval before it is approved.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from ultron.core.paths import get_config_dir

STORES: dict[str, dict[str, str]] = {
    "amazon": {
        "name": "Amazon",
        "url": "https://www.amazon.com/s?k={query}",
    },
    "walmart": {
        "name": "Walmart",
        "url": "https://www.walmart.com/search?q={query}",
    },
    "target": {
        "name": "Target",
        "url": "https://www.target.com/s?searchTerm={query}",
    },
    "best buy": {
        "name": "Best Buy",
        "url": "https://www.bestbuy.com/site/searchpage.jsp?st={query}",
    },
    "ebay": {
        "name": "eBay",
        "url": "https://www.ebay.com/sch/i.html?_nkw={query}",
    },
    "etsy": {
        "name": "Etsy",
        "url": "https://www.etsy.com/search?q={query}",
    },
    "costco": {
        "name": "Costco",
        "url": "https://www.costco.com/CatalogSearch?keyword={query}",
    },
    "home depot": {
        "name": "Home Depot",
        "url": "https://www.homedepot.com/s/{query}",
    },
    "ikea": {
        "name": "IKEA",
        "url": "https://www.ikea.com/us/en/search/?q={query}",
    },
    "apple": {
        "name": "Apple",
        "url": "https://www.apple.com/us/search/{query}",
    },
}

_STORE_ALIASES = {
    "bestbuy": "best buy",
    "best-buy": "best buy",
    "home-depot": "home depot",
    "homedepot": "home depot",
    "google shopping": "google shopping",
    "google_shopping": "google shopping",
}

GOOGLE_SHOPPING_URL = "https://www.google.com/search?tbm=shop&q={query}"

FOOD_DELIVERY: dict[str, dict[str, str]] = {
    "doordash": {
        "name": "DoorDash",
        "url": "https://www.doordash.com/search/store/{query}/",
    },
    "ubereats": {
        "name": "Uber Eats",
        "url": "https://www.ubereats.com/search?q={query}",
    },
    "grubhub": {
        "name": "Grubhub",
        "url": "https://www.grubhub.com/search?query={query}",
    },
    "instacart": {
        "name": "Instacart",
        "url": "https://www.instacart.com/store/s?k={query}",
    },
}

RESTAURANT_BOOKING: dict[str, dict[str, str]] = {
    "opentable": {
        "name": "OpenTable",
        "url": "https://www.opentable.com/s?term={query}&covers={party_size}",
    },
    "resy": {
        "name": "Resy",
        "url": "https://resy.com/cities/search?query={query}",
    },
    "yelp": {
        "name": "Yelp",
        "url": "https://www.yelp.com/search?find_desc={query}&find_loc={location}",
    },
}

TRAVEL_PROVIDERS: dict[str, dict[str, str]] = {
    "flights": {
        "google_flights": "https://www.google.com/travel/flights?q={query}",
        "kayak": "https://www.kayak.com/flights/{origin}-{destination}/{depart}",
        "expedia": (
            "https://www.expedia.com/Flights-Search?origin={origin}"
            "&destination={destination}&departure={depart}&return={return_date}"
        ),
    },
    "hotels": {
        "booking": (
            "https://www.booking.com/searchresults.html?ss={destination}"
            "&checkin={depart}&checkout={return_date}&group_adults={travelers}"
        ),
        "airbnb": (
            "https://www.airbnb.com/s/{destination}/homes?checkin={depart}"
            "&checkout={return_date}&adults={travelers}"
        ),
        "expedia": (
            "https://www.expedia.com/Hotel-Search?destination={destination}"
            "&startDate={depart}&endDate={return_date}&adults={travelers}"
        ),
    },
    "cars": {
        "rentalcars": (
            "https://www.rentalcars.com/SearchResults.do?location={destination}"
            "&pickUpDate={depart}&dropOffDate={return_date}"
        ),
        "expedia": "https://www.expedia.com/Car-Rental-Search?location={destination}",
        "turo": "https://turo.com/us/en/search?query={destination}",
    },
}

_ORDER_KINDS = {"shopping", "food", "restaurant", "travel"}
_CARD_LABEL_MAX = 60
_DIGIT_RUN = re.compile(r"\d{5,}")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _default_db() -> Path:
    return get_config_dir() / "errands.db"


def _clean(value: Any, limit: int = 160) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _q(value: Any) -> str:
    return quote_plus(_clean(value, 200))


def _domain_url(domain: str, query: str) -> str:
    host = re.sub(r"^https?://", "", domain.strip().lower()).split("/")[0]
    if not re.fullmatch(r"[a-z0-9][a-z0-9.\-]*\.[a-z]{2,}", host):
        raise ValueError(f"'{domain}' is not a store domain.")
    return f"https://{host}/search?q={quote_plus(query)}"


def find_products(
    query: str, store: str = "", stores: list[str] | None = None
) -> dict[str, Any]:
    """Return provider search links for a product query."""
    q = _clean(query, 200)
    if not q:
        raise ValueError("A product search needs a query.")
    wanted = [_clean(s, 80).lower() for s in (stores or []) if _clean(s, 80)]
    if _clean(store, 80):
        wanted.insert(0, _clean(store, 80).lower())
    links: list[dict[str, str]] = []
    if wanted:
        for raw in wanted:
            key = _STORE_ALIASES.get(raw, raw)
            if key == "google shopping":
                links.append(
                    {
                        "provider": "google_shopping",
                        "name": "Google Shopping",
                        "url": GOOGLE_SHOPPING_URL.format(query=_q(q)),
                    }
                )
            elif key in STORES:
                spec = STORES[key]
                links.append(
                    {
                        "provider": key.replace(" ", "_"),
                        "name": spec["name"],
                        "url": spec["url"].format(query=_q(q)),
                    }
                )
            elif "." in key:
                links.append(
                    {
                        "provider": "store",
                        "name": key,
                        "url": _domain_url(key, q),
                    }
                )
            else:
                raise ValueError(f"Unknown store '{raw}'.")
    else:
        for key, spec in STORES.items():
            links.append(
                {
                    "provider": key.replace(" ", "_"),
                    "name": spec["name"],
                    "url": spec["url"].format(query=_q(q)),
                }
            )
        links.append(
            {
                "provider": "google_shopping",
                "name": "Google Shopping (many more stores)",
                "url": GOOGLE_SHOPPING_URL.format(query=_q(q)),
            }
        )
    return {"query": q, "links": links}


def find_food(
    query: str,
    location: str = "",
    mode: str = "delivery",
    party_size: int = 2,
) -> dict[str, Any]:
    """Return delivery or restaurant-table search links."""
    q = _clean(query, 160)
    if not q:
        raise ValueError("A food search needs a dish, cuisine or restaurant.")
    mode_key = _clean(mode, 20).lower()
    if mode_key in {"table", "restaurant", "reservation", "book"}:
        try:
            covers = max(1, min(int(party_size or 2), 50))
        except (TypeError, ValueError):
            covers = 2
        links = [
            {
                "provider": key,
                "name": spec["name"],
                "url": spec["url"].format(
                    query=_q(q), location=_q(location or "near me"), party_size=covers
                ),
            }
            for key, spec in RESTAURANT_BOOKING.items()
        ]
        return {"query": q, "mode": "table", "location": location, "links": links}
    links = [
        {
            "provider": key,
            "name": spec["name"],
            "url": spec["url"].format(query=_q(q)),
        }
        for key, spec in FOOD_DELIVERY.items()
    ]
    return {"query": q, "mode": "delivery", "location": location, "links": links}


def _check_date(value: str, field: str) -> str:
    text = _clean(value, 20)
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"'{field}' must be YYYY-MM-DD.") from exc
    return text


def search_travel(
    kind: str,
    destination: str,
    origin: str = "",
    depart: str = "",
    return_date: str = "",
    travelers: int = 1,
) -> dict[str, Any]:
    """Return flight, hotel or rental-car search links."""
    kind_key = _clean(kind, 20).lower()
    aliases = {"flight": "flights", "hotel": "hotels", "car": "cars", "rental": "cars"}
    kind_key = aliases.get(kind_key, kind_key)
    if kind_key not in TRAVEL_PROVIDERS:
        raise ValueError("kind must be flights, hotels or cars.")
    dest = _clean(destination, 120)
    if not dest:
        raise ValueError("A destination is needed.")
    try:
        people = max(1, min(int(travelers or 1), 30))
    except (TypeError, ValueError):
        people = 1
    dep = _check_date(depart, "depart") if _clean(depart, 20) else ""
    ret = _check_date(return_date, "return_date") if _clean(return_date, 20) else ""
    if kind_key == "flights" and not dep:
        raise ValueError("Flights need a depart date (YYYY-MM-DD).")
    if kind_key in {"hotels", "cars"} and not (dep and ret):
        raise ValueError(f"{kind_key.title()} need depart and return dates.")
    if dep and ret and ret < dep:
        raise ValueError("return_date must be on or after depart.")
    origin_text = _clean(origin, 120) or "my city"
    trip = f"from {origin_text} to {dest}" if kind_key == "flights" else f"in {dest}"
    q = f"{kind_key} {trip}"
    if dep:
        q += f" on {dep}"
    if ret:
        q += f" through {ret}"
    q += f" for {people} traveler{'s' if people != 1 else ''}"
    mapping = {
        "origin": _q(origin_text),
        "destination": _q(dest),
        "depart": dep,
        "return_date": ret or dep,
        "travelers": str(people),
        "query": _q(q),
    }
    links = [
        {
            "provider": provider,
            "url": template.format(**mapping),
        }
        for provider, template in TRAVEL_PROVIDERS[kind_key].items()
    ]
    return {
        "kind": kind_key,
        "origin": origin_text,
        "destination": dest,
        "depart": dep,
        "return_date": ret,
        "travelers": people,
        "links": links,
    }


def plan_trip(
    destination: str,
    origin: str = "",
    depart: str = "",
    return_date: str = "",
    travelers: int = 1,
    interests: list[str] | None = None,
) -> dict[str, Any]:
    """Build a trip plan: dates, nights and links for flights, hotels and cars."""
    dep = _check_date(depart, "depart")
    ret = _check_date(return_date, "return_date")
    start = datetime.strptime(dep, "%Y-%m-%d")
    end = datetime.strptime(ret, "%Y-%m-%d")
    if end < start:
        raise ValueError("return_date must be on or after depart.")
    nights = (end - start).days
    try:
        people = max(1, min(int(travelers or 1), 30))
    except (TypeError, ValueError):
        people = 1
    clean_interests = [
        _clean(item, 60) for item in (interests or []) if _clean(item, 60)
    ][:10]
    plan: dict[str, Any] = {
        "origin": _clean(origin, 120) or "my city",
        "destination": _clean(destination, 120),
        "depart": dep,
        "return_date": ret,
        "nights": nights,
        "travelers": people,
        "interests": clean_interests,
        "links": {},
    }
    if not plan["destination"]:
        raise ValueError("A destination is needed.")
    for kind, key in (("flights", "flights"), ("hotels", "hotels"), ("cars", "cars")):
        plan["links"][key] = search_travel(
            kind,
            destination=plan["destination"],
            origin=plan["origin"],
            depart=dep,
            return_date=ret,
            travelers=people,
        )["links"]
    return plan


class ErrandStore:
    """SQLite store for safe card references and approval-gated drafts."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self._path = Path(db_path) if db_path else _default_db()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._create_tables()

    def _create_tables(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS cards (
                id TEXT PRIMARY KEY,
                label TEXT NOT NULL,
                brand TEXT NOT NULL,
                last4 TEXT NOT NULL,
                holder TEXT DEFAULT '',
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS orders (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                merchant TEXT NOT NULL,
                details TEXT NOT NULL,
                amount_cents INTEGER,
                currency TEXT NOT NULL DEFAULT 'USD',
                card_id TEXT DEFAULT '',
                status TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    # -- cards -------------------------------------------------------------

    def save_card(
        self, label: str, brand: str, last4: str, holder: str = ""
    ) -> dict[str, Any]:
        """Store a card reference. Only the last four digits are kept."""
        label = _clean(label, _CARD_LABEL_MAX) or "Saved card"
        brand = _clean(brand, 30)
        holder = _clean(holder, 80)
        last4 = _clean(last4, 8)
        if not brand:
            raise ValueError("A card brand is needed.")
        if not re.fullmatch(r"\d{4}", last4):
            raise ValueError("Only the last 4 digits of a card can be saved.")
        for value in (label, brand, holder):
            if _DIGIT_RUN.search(value):
                raise ValueError(
                    "Do not enter a full card number, expiry or CVV. "
                    "Only a label, brand and last 4 digits are stored."
                )
        card_id = uuid.uuid4().hex[:10]
        now = time.time()
        self._conn.execute(
            "INSERT INTO cards (id, label, brand, last4, holder, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (card_id, label, brand, last4, holder, now),
        )
        self._conn.commit()
        return {
            "id": card_id,
            "label": label,
            "brand": brand,
            "last4": last4,
            "holder": holder,
        }

    def get_card(self, card_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT id, label, brand, last4, holder FROM cards WHERE id = ?",
            (_clean(card_id, 40),),
        ).fetchone()
        return dict(row) if row else None

    def list_cards(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT id, label, brand, last4, holder FROM cards ORDER BY created_at"
        ).fetchall()
        return [dict(r) for r in rows]

    def delete_card(self, card_id: str) -> bool:
        cur = self._conn.execute(
            "DELETE FROM cards WHERE id = ?", (_clean(card_id, 40),)
        )
        self._conn.commit()
        return cur.rowcount > 0

    # -- orders / bookings -------------------------------------------------

    def create_draft(
        self,
        kind: str,
        title: str,
        merchant: str,
        details: dict[str, Any],
        *,
        amount_cents: int | None = None,
        currency: str = "USD",
        card_id: str = "",
    ) -> dict[str, Any]:
        kind_key = _clean(kind, 20).lower()
        if kind_key not in _ORDER_KINDS:
            raise ValueError("kind must be shopping, food, restaurant or travel.")
        title_text = _clean(title, 160)
        merchant_text = _clean(merchant, 120)
        if not title_text or not merchant_text:
            raise ValueError("A title and merchant are needed.")
        if not isinstance(details, dict) or not details:
            raise ValueError("Order details are needed.")
        card_ref = _clean(card_id, 40)
        if card_ref and self.get_card(card_ref) is None:
            raise ValueError(f"No saved card with id '{card_ref}'.")
        if amount_cents is not None and amount_cents < 0:
            raise ValueError("amount_cents cannot be negative.")
        order_id = uuid.uuid4().hex[:10]
        now = time.time()
        self._conn.execute(
            "INSERT INTO orders (id, kind, title, merchant, details, amount_cents,"
            " currency, card_id, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                order_id,
                kind_key,
                title_text,
                merchant_text,
                json.dumps(details, ensure_ascii=False, default=str),
                amount_cents,
                _clean(currency, 8).upper() or "USD",
                card_ref,
                "pending_approval",
                now,
                now,
            ),
        )
        self._conn.commit()
        return self.get(order_id) or {}

    def get(self, order_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM orders WHERE id = ?", (_clean(order_id, 40),)
        ).fetchone()
        if row is None:
            return None
        record = dict(row)
        try:
            record["details"] = json.loads(record.get("details") or "{}")
        except ValueError:
            record["details"] = {}
        return record

    def list_drafts(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT id FROM orders ORDER BY created_at DESC LIMIT ?",
            (max(1, min(int(limit or 20), 100)),),
        ).fetchall()
        return [r for r in (self.get(row["id"]) for row in rows) if r]

    def approve(self, order_id: str) -> dict[str, Any]:
        record = self.get(order_id)
        if record is None:
            raise ValueError("No order or booking with that id.")
        if record["status"] != "pending_approval":
            raise ValueError(f"That item is already {record['status']}.")
        now = time.time()
        self._conn.execute(
            "UPDATE orders SET status = ?, updated_at = ? WHERE id = ?",
            ("approved", now, record["id"]),
        )
        self._conn.commit()
        updated = self.get(record["id"])
        assert updated is not None
        return updated

    def cancel(self, order_id: str) -> dict[str, Any]:
        record = self.get(order_id)
        if record is None:
            raise ValueError("No order or booking with that id.")
        if record["status"] not in {"pending_approval", "approved"}:
            raise ValueError(f"That item is already {record['status']}.")
        self._conn.execute(
            "UPDATE orders SET status = ?, updated_at = ? WHERE id = ?",
            ("cancelled", time.time(), record["id"]),
        )
        self._conn.commit()
        updated = self.get(record["id"])
        assert updated is not None
        return updated


def share_email_valid(address: str) -> bool:
    return bool(_EMAIL_RE.fullmatch(_clean(address, 254)))


__all__ = [
    "ErrandStore",
    "FOOD_DELIVERY",
    "RESTAURANT_BOOKING",
    "STORES",
    "TRAVEL_PROVIDERS",
    "find_food",
    "find_products",
    "plan_trip",
    "search_travel",
    "share_email_valid",
]
