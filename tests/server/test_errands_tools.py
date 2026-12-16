"""Tests for errands: shopping, food, travel, cards and approval flow."""

from __future__ import annotations

import pytest

from ultron import errands
from ultron.server import errands_control as control


@pytest.fixture()
def store_path(tmp_path, monkeypatch):
    path = tmp_path / "errands.db"
    monkeypatch.setattr(errands, "_default_db", lambda: path)
    return path


def test_find_products_covers_major_stores_and_quotes_query():
    hits = errands.find_products("red running shoes")
    names = {link["name"] for link in hits["links"]}
    assert {"Amazon", "Walmart", "Target", "Best Buy"} <= names
    assert any("google" in link["provider"] for link in hits["links"])
    amazon = next(link for link in hits["links"] if link["name"] == "Amazon")
    assert "red+running+shoes" in amazon["url"]


def test_find_products_single_store_and_custom_domain():
    one = errands.find_products("shoes", store="bestbuy")
    assert len(one["links"]) == 1
    assert "bestbuy.com" in one["links"][0]["url"]

    custom = errands.find_products("shoes", store="https://shop.example.com/path")
    assert custom["links"][0]["url"] == "https://shop.example.com/search?q=shoes"

    with pytest.raises(ValueError):
        errands.find_products("shoes", store="unknown-store")


def test_food_and_travel_links_validate_inputs():
    delivery = errands.find_food("pizza", location="Pune")
    assert {link["provider"] for link in delivery["links"]} >= {
        "doordash",
        "ubereats",
    }
    table = errands.find_food("sushi", mode="table", party_size=4)
    opentable = next(link for link in table["links"] if link["provider"] == "opentable")
    assert "covers=4" in opentable["url"]

    flights = errands.search_travel(
        "flights", origin="Pune", destination="Delhi", depart="2030-01-10"
    )
    assert flights["links"]
    with pytest.raises(ValueError):
        errands.search_travel("flights", destination="Delhi", depart="10-01-2030")
    hotels = errands.search_travel(
        "hotel",
        destination="Paris",
        depart="2030-05-01",
        return_date="2030-05-05",
        travelers=2,
    )
    assert any("checkin=2030-05-01" in link["url"] for link in hotels["links"])


def test_plan_trip_combines_flights_hotels_and_cars(store_path):
    plan = control.run(
        "plan_trip",
        {
            "origin": "Pune",
            "destination": "Goa",
            "depart": "2030-03-01",
            "return_date": "2030-03-04",
            "travelers": 2,
            "interests": ["beaches", "food"],
        },
        "plan a trip to Goa",
    )
    assert plan["nights"] == 3
    assert set(plan["links"]) == {"flights", "hotels", "cars"}
    assert plan["interests"] == ["beaches", "food"]
    with pytest.raises(ValueError):
        errands.plan_trip(
            destination="Goa", depart="2030-03-04", return_date="2030-03-01"
        )
    bad = control.run(
        "plan_trip",
        {
            "destination": "Goa",
            "depart": "2030-03-04",
            "return_date": "2030-03-01",
        },
        "plan a trip",
    )
    assert "couldn't do that" in bad


def test_order_gates_and_input_validation(store_path):
    found = control.run(
        "place_order",
        {
            "kind": "shopping",
            "merchant": "Amazon",
            "title": "Shoes",
            "items": ["shoes"],
        },
        "find me shoes on amazon",
    )
    assert found.startswith("Only place an order")

    negative = control.run(
        "place_order",
        {
            "kind": "shopping",
            "merchant": "Amazon",
            "title": "Shoes",
            "items": ["shoes"],
            "amount_cents": -5,
        },
        "buy shoes",
    )
    assert "negative" in negative

    bad_party = control.run(
        "book_table",
        {"restaurant": "Cafe", "date": "2030-01-10", "time": "19:30", "party_size": 0},
        "book a table",
    )
    assert "between 1 and 50" in bad_party
    bad_date = control.run(
        "book_table",
        {"restaurant": "Cafe", "date": "10-01-2030", "time": "19:30", "party_size": 2},
        "book a table",
    )
    assert "YYYY-MM-DD" in bad_date
    bad_time = control.run(
        "book_table",
        {"restaurant": "Cafe", "date": "2030-01-10", "time": "25:99", "party_size": 2},
        "book a table",
    )
    assert "table time" in bad_time
    bad_travel = control.run(
        "book_travel",
        {
            "kind": "hotels",
            "provider": "Booking",
            "destination": "Paris",
            "depart": "05-01-2030",
        },
        "book a hotel",
    )
    assert "travel date" in bad_travel
    bad_travel_iso = control.run(
        "book_travel",
        {
            "kind": "hotels",
            "provider": "Booking",
            "destination": "Paris",
            "depart": "2030-1-05",
        },
        "book a hotel",
    )
    assert "travel date" in bad_travel_iso
    assert (
        errands.plan_trip(
            destination="Goa",
            depart="2030-03-01",
            return_date="2030-03-02",
            travelers="bad",
        )["travelers"]
        == 1
    )
    with pytest.raises(ValueError):
        errands.search_travel(
            "hotels",
            destination="Paris",
            depart="2030-05-05",
            return_date="2030-05-01",
        )


def test_brain_confirm_runs_errand_approval(store_path, monkeypatch):
    from ultron.server import ultron_brain

    monkeypatch.setattr(ultron_brain, "log_action", lambda *a, **k: None)

    card = control.run(
        "save_card",
        {"label": "Personal", "brand": "Visa", "last4": "4242"},
        "save my visa card",
    )["saved_card"]
    pending = control.run(
        "place_order",
        {
            "kind": "shopping",
            "merchant": "Amazon",
            "title": "Shoes",
            "items": ["shoes"],
            "card_id": card["id"],
        },
        "buy shoes",
    )
    draft = {
        "kind": "pc",
        "mod": "ultron.server.errands_control",
        "say": pending["confirm"],
        "action": pending["action"],
        "args": pending["args"],
    }
    reply = ultron_brain._approved("conv", draft, "yes")
    assert reply is not None and reply.startswith("Approved.")
    record = errands.ErrandStore().get(pending["args"]["order_id"])
    assert record["status"] == "approved"


def test_save_card_only_keeps_last_four(store_path):
    res = control.run(
        "save_card",
        {"label": "Personal", "brand": "Visa", "last4": "4242", "holder": "A User"},
        "save my visa card ending 4242",
    )
    assert "saved_card" in res
    assert res["saved_card"]["last4"] == "4242"
    guarded = control.run(
        "save_card",
        {"label": "Personal", "brand": "Visa", "last4": "4242"},
        "hello",
    )
    assert guarded.startswith("Only save")
    bad = control.run(
        "save_card",
        {"label": "4242424242424242", "brand": "Visa", "last4": "4242"},
        "save my card",
    )
    assert "Do not enter a full card number" in bad
    bad2 = control.run(
        "save_card",
        {"label": "Personal", "brand": "Visa", "last4": "424"},
        "save my card",
    )
    assert "last 4 digits" in bad2
    bad3 = control.run(
        "save_card",
        {"label": "4242 4242 4242 4242", "brand": "Visa", "last4": "4242"},
        "save my card",
    )
    assert "Do not enter a full card number" in bad3
    listed = control.run("list_saved_cards", {}, "")
    assert len(listed["cards"]) == 1


def test_order_requires_confirmation_and_approval(store_path):
    card = control.run(
        "save_card",
        {"label": "Personal", "brand": "Visa", "last4": "4242"},
        "save my visa card",
    )["saved_card"]

    # Without the user asking to order, nothing is prepared.
    denied = control.run(
        "place_order",
        {
            "kind": "shopping",
            "merchant": "Amazon",
            "title": "Running shoes",
            "items": ["shoes"],
        },
        "what is the weather?",
    )
    assert denied.startswith("Only place an order")

    prepared = control.run(
        "place_order",
        {
            "kind": "shopping",
            "merchant": "Amazon",
            "title": "Running shoes",
            "items": [{"name": "shoes", "quantity": 1, "price": "$50"}],
            "card_id": card["id"],
            "amount_cents": 5000,
        },
        "buy running shoes on amazon",
    )
    assert prepared["action"] == "approve_payment"
    order_id = prepared["args"]["order_id"]
    record = errands.ErrandStore().get(order_id)
    assert record["status"] == "pending_approval"
    assert "ending 4242" in prepared["confirm"]
    assert "424242" not in prepared["confirm"]

    approved = control.execute("approve_payment", {"order_id": order_id})
    assert approved.startswith("Approved.")
    assert errands.ErrandStore().get(order_id)["status"] == "approved"
    again = control.execute("approve_payment", {"order_id": order_id})
    assert again.startswith("The order tools couldn't do that:")


def test_booking_and_order_status(store_path):
    table = control.run(
        "book_table",
        {
            "restaurant": "Cafe Goodluck",
            "date": "2030-01-10",
            "time": "19:30",
            "party_size": 2,
        },
        "book a table at Cafe Goodluck",
    )
    assert table["action"] == "approve_booking"
    approved = control.execute("approve_booking", table["args"])
    assert approved.startswith("Approved.")

    trip = control.run(
        "book_travel",
        {
            "kind": "hotels",
            "provider": "Booking",
            "destination": "Paris",
            "depart": "2030-05-01",
            "return_date": "2030-05-05",
            "travelers": 2,
        },
        "book a hotel in Paris",
    )
    assert trip["action"] == "approve_booking"
    status = control.run("order_status", {}, "")
    assert len(status["orders"]) == 2
    one = control.run("order_status", {"order_id": trip["args"]["order_id"]}, "")
    assert one["order"]["merchant"] == "Booking"
