from copy import deepcopy
from datetime import datetime, timedelta

import pytest

import orders
from orders import cancel_order


NOW = datetime(2026, 12, 31, 12, 0, 0)


@pytest.fixture(autouse=True)
def fixed_time(monkeypatch):
    monkeypatch.setattr(orders, "get_current_datetime", lambda: NOW)


def make_order(status, minutes=0, seconds=0, payment_method="CARD"):
    """Buduje zamówienie utworzone podaną liczbę minut i sekund temu."""
    created_at = NOW - timedelta(minutes=minutes, seconds=seconds)
    return {
        "id": "ORD-0100",
        "customer_id": "CUS-001",
        "created_at": created_at.isoformat(timespec="seconds"),
        "status": status,
        "payment_method": payment_method,
        "delivery_method": "COURIER",
        "items": [{"product_id": "PRD-001", "quantity": 1, "unit_price": 329.90}],
        "total": 329.90,
    }


@pytest.mark.parametrize("minutes", [0, 31, 60 * 24 * 365])
def test_new_order_can_be_cancelled_at_any_time(minutes):
    order = make_order("NEW", minutes)

    cancel_order(order)

    assert order["status"] == "CANCELLED"


@pytest.mark.parametrize(
    ("status", "minutes", "seconds"),
    [
        ("PAID", 0, 0),
        ("PAID", 29, 59),
        ("PAID", 30, 0),
        ("PROCESSING", 0, 0),
        ("PROCESSING", 14, 59),
        ("PROCESSING", 15, 0),
    ],
)
def test_order_can_be_cancelled_within_limit(status, minutes, seconds):
    order = make_order(status, minutes, seconds)

    cancel_order(order)

    assert order["status"] == "CANCELLED"


@pytest.mark.parametrize(
    ("status", "minutes", "seconds", "limit"),
    [
        ("PAID", 30, 1, 30),
        ("PAID", 60 * 24, 0, 30),
        ("PROCESSING", 15, 1, 15),
        ("PROCESSING", 30, 0, 15),
    ],
)
def test_order_cannot_be_cancelled_after_limit(status, minutes, seconds, limit):
    order = make_order(status, minutes, seconds)

    with pytest.raises(ValueError, match=f"{status}.*więcej niż {limit} minut.*zwrotu"):
        cancel_order(order)


def test_fraction_of_second_does_not_exceed_limit(monkeypatch):
    monkeypatch.setattr(
        orders, "get_current_datetime", lambda: NOW.replace(microsecond=999999)
    )
    order = make_order("PROCESSING", 15)

    cancel_order(order)

    assert order["status"] == "CANCELLED"


@pytest.mark.parametrize("payment_method", orders.PAYMENT_METHODS)
def test_payment_method_does_not_change_limit(payment_method):
    in_time = make_order("PROCESSING", 15, payment_method=payment_method)
    too_late = make_order("PROCESSING", 15, 1, payment_method=payment_method)

    cancel_order(in_time)

    assert in_time["status"] == "CANCELLED"
    with pytest.raises(ValueError):
        cancel_order(too_late)


@pytest.mark.parametrize(
    ("status", "reason", "hint"),
    [
        ("SHIPPED", "przekazane do procesu dostawy", "proces zwrotu"),
        ("DELIVERED", "zostało już dostarczone", "procesie zwrotu"),
        ("CANCELLED", "już wcześniej anulowane", "szczegóły można sprawdzić"),
        ("UNKNOWN", "o statusie UNKNOWN nie można", "Trzeba najpierw wyjaśnić"),
    ],
)
def test_refusal_gives_reason_and_hint(status, reason, hint):
    order = make_order(status)

    with pytest.raises(ValueError) as error:
        cancel_order(order)

    assert reason in str(error.value)
    assert hint in str(error.value)


@pytest.mark.parametrize(
    ("status", "minutes"),
    [("PAID", 31), ("PROCESSING", 16), ("SHIPPED", 1), ("DELIVERED", 1), ("CANCELLED", 1)],
)
def test_refusal_does_not_change_order(status, minutes):
    order = make_order(status, minutes)
    before = deepcopy(order)

    with pytest.raises(ValueError):
        cancel_order(order)

    assert order == before


def test_cancellation_changes_only_status():
    order = make_order("PAID", 5)
    before = deepcopy(order)

    cancel_order(order)

    assert order == {**before, "status": "CANCELLED"}


@pytest.mark.parametrize("created_at", [None, "", "31.12.2026", "2026-12-31T12:00:01"])
@pytest.mark.parametrize("status", ["PAID", "PROCESSING"])
def test_order_with_wrong_date_is_refused(status, created_at):
    order = make_order(status)
    order["created_at"] = created_at

    with pytest.raises(ValueError, match="data utworzenia zamówienia jest niepoprawna"):
        cancel_order(order)

    assert order["status"] == status


def test_missing_date_matters_only_when_there_is_limit():
    new_order = make_order("NEW")
    paid_order = make_order("PAID")
    del new_order["created_at"], paid_order["created_at"]

    cancel_order(new_order)

    assert new_order["status"] == "CANCELLED"
    with pytest.raises(ValueError):
        cancel_order(paid_order)
