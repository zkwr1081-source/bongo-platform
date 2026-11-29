from __future__ import annotations

import pytest

from bongo.monetization.store import (
    accept_sales_quote,
    cancel_sales_order,
    create_sales_order,
    get_sales_order,
    list_sales_orders,
    mark_sales_delivered,
    mark_sales_paid,
    mark_sales_started,
    set_sales_quote,
)


def create_order(tmp_path, **overrides):
    values = {
        "service_id": "documents",
        "customer_user_id": 1001,
        "customer_chat_id": 1001,
        "customer_name": "Customer",
        "customer_username": "customer",
        "description": "تنسيق ملف من 12 صفحة",
    }
    values.update(overrides)
    return create_sales_order(tmp_path / "sales.sqlite3", **values)


def test_order_is_persisted_and_private_to_customer(tmp_path):
    path = tmp_path / "sales.sqlite3"
    order = create_order(tmp_path)
    assert order["status"] == "new"
    assert get_sales_order(path, order["order_id"])["service_id"] == "documents"
    assert len(list_sales_orders(path, customer_user_id=1001)) == 1
    assert list_sales_orders(path, customer_user_id=2002) == []


def test_complete_manual_payment_and_delivery_flow(tmp_path):
    path = tmp_path / "sales.sqlite3"
    order = create_order(tmp_path)
    quoted = set_sales_quote(path, order["order_id"], "18.50", "USD", "التسليم خلال يومين")
    assert quoted["status"] == "quoted"
    pending = accept_sales_quote(path, order["order_id"], 1001)
    assert pending["status"] == "payment_pending"
    with pytest.raises(ValueError, match="payment_must_be_verified"):
        mark_sales_paid(path, order["order_id"], payment_verified=False)
    paid = mark_sales_paid(path, order["order_id"], payment_verified=True)
    assert paid["status"] == "paid"
    started = mark_sales_started(path, order["order_id"])
    assert started["status"] == "paid"
    assert started["work_started_at"]
    with pytest.raises(ValueError, match="invalid_order_transition"):
        mark_sales_started(path, order["order_id"])
    delivered = mark_sales_delivered(path, order["order_id"], delivery_file_id="telegram-file-id")
    assert delivered["status"] == "delivered"
    assert delivered["delivery_file_id"] == "telegram-file-id"


def test_replayed_telegram_update_does_not_create_duplicate_order(tmp_path):
    path = tmp_path / "sales.sqlite3"
    first = create_sales_order(
        path,
        service_id="documents",
        customer_user_id=1001,
        customer_chat_id=1001,
        customer_name="Customer",
        description="تحويل ملف",
        idempotency_key="telegram-update-9001",
    )
    replay = create_sales_order(
        path,
        service_id="documents",
        customer_user_id=1001,
        customer_chat_id=1001,
        customer_name="Customer",
        description="تحويل ملف",
        idempotency_key="telegram-update-9001",
    )
    assert first["order_id"] == replay["order_id"]
    assert len(list_sales_orders(path, customer_user_id=1001)) == 1


def test_idempotency_key_cannot_be_reused_by_another_customer(tmp_path):
    path = tmp_path / "sales.sqlite3"
    create_sales_order(
        path,
        service_id="documents",
        customer_user_id=1001,
        customer_chat_id=1001,
        customer_name="Customer",
        description="تحويل ملف",
        idempotency_key="telegram-update-9002",
    )
    with pytest.raises(ValueError, match="idempotency_key_conflict"):
        create_sales_order(
            path,
            service_id="documents",
            customer_user_id=2002,
            customer_chat_id=2002,
            customer_name="Other",
            description="طلب مختلف",
            idempotency_key="telegram-update-9002",
        )


def test_quote_amount_must_be_finite_and_bounded(tmp_path):
    path = tmp_path / "sales.sqlite3"
    for amount in ("0", "-1", "NaN", "Infinity", "1e100", "1e-10"):
        order = create_order(tmp_path)
        with pytest.raises(ValueError, match="quote_amount_must_be_positive_and_bounded"):
            set_sales_quote(path, order["order_id"], amount, "USD")


def test_customer_cannot_accept_another_customers_quote(tmp_path):
    path = tmp_path / "sales.sqlite3"
    order = create_order(tmp_path)
    set_sales_quote(path, order["order_id"], "10", "USD")
    with pytest.raises(ValueError, match="order_not_found"):
        accept_sales_quote(path, order["order_id"], 9999)


def test_invalid_service_and_description_are_rejected(tmp_path):
    with pytest.raises(ValueError, match="unknown_service"):
        create_order(tmp_path, service_id="not-a-service")
    with pytest.raises(ValueError, match="description_must_be"):
        create_order(tmp_path, description=" ")


def test_invalid_transitions_are_rejected(tmp_path):
    path = tmp_path / "sales.sqlite3"
    order = create_order(tmp_path)
    with pytest.raises(ValueError, match="invalid_order_transition"):
        mark_sales_paid(path, order["order_id"], payment_verified=True)
    with pytest.raises(ValueError, match="work_not_started"):
        mark_sales_delivered(path, order["order_id"], delivery_file_id="x")
    with pytest.raises(ValueError, match="invalid_order_transition"):
        mark_sales_started(path, order["order_id"])


def test_cancelled_order_cannot_be_quoted(tmp_path):
    path = tmp_path / "sales.sqlite3"
    order = create_order(tmp_path)
    cancel_sales_order(path, order["order_id"])
    with pytest.raises(ValueError, match="invalid_order_transition"):
        set_sales_quote(path, order["order_id"], "5", "USD")
