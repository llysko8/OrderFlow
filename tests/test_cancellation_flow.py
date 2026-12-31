import json
from datetime import datetime, timedelta

import pytest

import main
import orders
import storage


NOW = datetime(2026, 12, 31, 12, 0, 0)
QUESTION = "Czy na pewno anulować to zamówienie?"


def make_order(order_id, status, minutes, payment_method):
    created_at = NOW - timedelta(minutes=minutes)
    return {
        "id": order_id,
        "customer_id": "CUS-001",
        "created_at": created_at.isoformat(timespec="seconds"),
        "status": status,
        "payment_method": payment_method,
        "delivery_method": "COURIER",
        "items": [{"product_id": "PRD-001", "quantity": 2, "unit_price": 100.00}],
        "total": 200.00,
    }


@pytest.fixture
def orders_file(tmp_path, monkeypatch):
    """Podmienia katalog danych, żeby testy nie ruszały prawdziwych plików."""
    customers = [
        {
            "id": "CUS-001",
            "first_name": "Anna",
            "last_name": "Kowalska",
            "email": "anna@example.com",
        }
    ]
    products = [
        {
            "id": "PRD-001",
            "name": "Lampka",
            "category": "Dom i biuro",
            "price": 120.00,
            "available": True,
        }
    ]
    records = [
        make_order("ORD-0001", "NEW", 600, "CARD"),
        make_order("ORD-0002", "PAID", 10, "CARD"),
        make_order("ORD-0003", "PROCESSING", 10, "TRANSFER"),
        make_order("ORD-0004", "PROCESSING", 10, "CASH_ON_DELIVERY"),
        make_order("ORD-0005", "SHIPPED", 10, "CARD"),
        make_order("ORD-0006", "PAID", 31, "CARD"),
    ]
    for name, data in (("customers", customers), ("products", products), ("orders", records)):
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(storage, "DATA_DIRECTORY", tmp_path)
    monkeypatch.setattr(orders, "get_current_datetime", lambda: NOW)
    return tmp_path / "orders.json"


@pytest.fixture
def type_in(monkeypatch):
    """Podaje kolejne odpowiedzi zamiast klawiatury."""

    def set_answers(*answers):
        remaining = iter(answers)
        monkeypatch.setattr("builtins.input", lambda prompt="": print(prompt) or next(remaining))

    return set_answers


def read_orders(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_statuses(path):
    return {order["id"]: order["status"] for order in read_orders(path)}


@pytest.mark.parametrize("answer", ["t", "T", "tak", " Tak "])
def test_confirmed_cancellation_is_saved(orders_file, type_in, capsys, answer):
    before = read_orders(orders_file)
    type_in("ord-0001", answer)

    main.handle_order_cancellation()

    after = read_orders(orders_file)
    assert after[0] == {**before[0], "status": "CANCELLED"}
    assert after[1:] == before[1:]
    assert "Zamówienie ORD-0001 zostało anulowane." in capsys.readouterr().out


@pytest.mark.parametrize("answer", ["n", "", "x"])
def test_nothing_changes_without_confirmation(orders_file, type_in, capsys, answer):
    before = orders_file.read_bytes()
    type_in("ORD-0001", answer)

    main.handle_order_cancellation()

    assert orders_file.read_bytes() == before
    assert "Zamówienie pozostaje bez zmian." in capsys.readouterr().out


def test_employee_sees_order_details_before_confirmation(orders_file, type_in, capsys):
    type_in("ORD-0002", "n")

    main.handle_order_cancellation()

    shown_before_question = capsys.readouterr().out.split(QUESTION)[0]
    for text in ("ORD-0002", "PAID", "CARD", "Anna Kowalska", "Lampka", "200.00 zł"):
        assert text in shown_before_question


@pytest.mark.parametrize(
    ("order_id", "message"),
    [
        ("123", "powinno mieć format ORD-0001"),
        ("ORD-9999", "Nie znaleziono zamówienia o ID ORD-9999"),
        ("ORD-0005", "przekazane do procesu dostawy"),
        ("ORD-0006", "więcej niż 30 minut"),
    ],
)
def test_refused_operation_does_not_ask_or_save(orders_file, type_in, capsys, order_id, message):
    before = orders_file.read_bytes()
    type_in(order_id)

    main.handle_order_cancellation()

    output = capsys.readouterr().out
    assert message in output
    assert QUESTION not in output
    assert orders_file.read_bytes() == before


def test_order_without_customer_is_not_cancelled(orders_file, type_in, capsys):
    (orders_file.parent / "customers.json").write_text("[]", encoding="utf-8")
    before = orders_file.read_bytes()
    type_in("ORD-0001")

    main.handle_order_cancellation()

    assert "nieistniejącego klienta" in capsys.readouterr().out
    assert orders_file.read_bytes() == before


def test_limit_is_checked_again_after_confirmation(orders_file, monkeypatch, capsys):
    before = orders_file.read_bytes()
    answers = iter(["ORD-0003", "t"])

    def answer_after_ten_minutes(prompt=""):
        answer = next(answers)
        if answer == "t":
            later = NOW + timedelta(minutes=10)
            monkeypatch.setattr(orders, "get_current_datetime", lambda: later)
        return answer

    monkeypatch.setattr("builtins.input", answer_after_ten_minutes)

    main.handle_order_cancellation()

    assert "więcej niż 15 minut" in capsys.readouterr().out
    assert orders_file.read_bytes() == before


@pytest.mark.parametrize(
    ("order_id", "refund_expected"),
    [("ORD-0001", False), ("ORD-0002", True), ("ORD-0003", True), ("ORD-0004", False)],
    ids=["NEW-CARD", "PAID-CARD", "PROCESSING-TRANSFER", "PROCESSING-CASH_ON_DELIVERY"],
)
def test_refund_information_only_for_paid_orders(
    orders_file, type_in, capsys, order_id, refund_expected
):
    type_in(order_id, "t")

    main.handle_order_cancellation()

    output = capsys.readouterr().out
    assert read_statuses(orders_file)[order_id] == "CANCELLED"
    assert ("Wymagany jest ręczny zwrot środków" in output) is refund_expected


def test_cancelled_order_stays_in_list_search_and_report(orders_file, type_in, capsys):
    type_in("6", "ORD-0002", "t", "1", "2", "ORD-0002", "5", "0")

    main.main()

    output = capsys.readouterr().out
    order_list = output.split("LISTA ZAMÓWIEŃ")[1].split("ORDERFLOW")[0]
    details = output.split("SZCZEGÓŁY ZAMÓWIENIA")[1].split("ORDERFLOW")[0]
    report = output.split("RAPORT ZAMÓWIEŃ")[1].split("ORDERFLOW")[0]
    assert "CANCELLED" in next(line for line in order_list.splitlines() if "ORD-0002" in line)
    assert "Status: CANCELLED" in details
    assert "Liczba zamówień: 6" in report
    assert "Łączna wartość: 1200.00 zł" in report
    assert "CANCELLED              1        200.00 zł" in report


def test_standard_status_change_works_as_before(orders_file, type_in, capsys):
    type_in("4", "ORD-0001", "2", "4", "ORD-0005", "1", "0")

    main.main()

    statuses = read_statuses(orders_file)
    assert statuses["ORD-0001"] == "PAID"
    assert statuses["ORD-0005"] == "NEW"
    assert "CANCELLED" not in capsys.readouterr().out


def test_standard_status_change_does_not_touch_cancelled_order(orders_file, type_in, capsys):
    type_in("6", "ORD-0001", "t", "4", "ORD-0001", "1", "0")

    main.main()

    assert read_statuses(orders_file)["ORD-0001"] == "CANCELLED"
    assert "Statusu zamówienia anulowanego nie można zmienić." in capsys.readouterr().out


def test_new_order_can_be_created_and_cancelled(orders_file, type_in, capsys):
    type_in("3", "CUS-001", "PRD-001", "1", "", "1", "1", "6", "ORD-0007", "t", "0")

    main.main()

    assert read_statuses(orders_file)["ORD-0007"] == "CANCELLED"
    assert "Utworzono zamówienie ORD-0007" in capsys.readouterr().out
