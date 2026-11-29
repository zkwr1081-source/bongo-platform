"""Durable SQLite order workflow for quote-based service sales."""

from __future__ import annotations

import re
import sqlite3
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from uuid import uuid4

from .services import get_service

STATUSES = frozenset(
    {"new", "quoted", "payment_pending", "paid", "delivered", "cancelled"}
)
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


def _connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=15000")
    connection.execute("PRAGMA journal_mode=WAL")
    return connection


def initialize_sales_db(db_path: str | Path) -> None:
    with _connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS sales_orders (
                order_id TEXT PRIMARY KEY,
                service_id TEXT NOT NULL,
                service_name TEXT NOT NULL,
                customer_user_id INTEGER NOT NULL,
                customer_chat_id INTEGER NOT NULL,
                customer_name TEXT NOT NULL,
                customer_username TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL,
                status TEXT NOT NULL CHECK (
                    status IN ('new', 'quoted', 'payment_pending', 'paid', 'delivered', 'cancelled')
                ),
                quote_amount TEXT,
                quote_currency TEXT,
                quote_note TEXT NOT NULL DEFAULT '',
                delivery_file_id TEXT,
                work_started_at TEXT,
                source_update_id TEXT,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
            )
            """
        )
        columns = {row[1] for row in connection.execute("PRAGMA table_info(sales_orders)")}
        if "source_update_id" not in columns:
            connection.execute("ALTER TABLE sales_orders ADD COLUMN source_update_id TEXT")
        if "work_started_at" not in columns:
            connection.execute("ALTER TABLE sales_orders ADD COLUMN work_started_at TEXT")
        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_sales_update_id "
            "ON sales_orders(source_update_id) WHERE source_update_id IS NOT NULL"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_sales_customer "
            "ON sales_orders(customer_user_id, created_at DESC)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_sales_status "
            "ON sales_orders(status, created_at DESC)"
        )


def _as_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def create_sales_order(
    db_path: str | Path,
    *,
    service_id: str,
    customer_user_id: int,
    customer_chat_id: int,
    customer_name: str,
    customer_username: str = "",
    description: str,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    service = get_service(service_id)
    if service is None:
        raise ValueError("unknown_service")
    details = description.strip()
    if not details or len(details) > 2000:
        raise ValueError("description_must_be_1_to_2000_characters")
    if not isinstance(customer_user_id, int) or not isinstance(customer_chat_id, int):
        raise ValueError("invalid_customer_identity")

    initialize_sales_db(db_path)
    order_id = uuid4().hex[:12].upper()
    with _connect(db_path) as connection:
        values = (
            order_id,
            service_id,
            service["name"],
            customer_user_id,
            customer_chat_id,
            customer_name.strip()[:120] or "عميل",
            customer_username.strip().lstrip("@")[:64],
            details,
            idempotency_key,
        )
        if idempotency_key:
            connection.execute(
                """
                INSERT OR IGNORE INTO sales_orders (
                    order_id, service_id, service_name, customer_user_id,
                    customer_chat_id, customer_name, customer_username,
                    description, status, source_update_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'new', ?)
                """,
                values,
            )
            row = connection.execute(
                "SELECT * FROM sales_orders WHERE source_update_id = ?",
                (idempotency_key,),
            ).fetchone()
            if row is None:
                raise RuntimeError("order_insert_conflict")
            if row["customer_user_id"] != customer_user_id:
                raise ValueError("idempotency_key_conflict")
        else:
            connection.execute(
                """
                INSERT INTO sales_orders (
                    order_id, service_id, service_name, customer_user_id,
                    customer_chat_id, customer_name, customer_username,
                    description, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'new')
                """,
                values[:-1],
            )
            row = connection.execute(
                "SELECT * FROM sales_orders WHERE order_id = ?", (order_id,)
            ).fetchone()
    return _as_dict(row) or {}


def get_sales_order(db_path: str | Path, order_id: str) -> dict[str, Any] | None:
    initialize_sales_db(db_path)
    with _connect(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM sales_orders WHERE order_id = ?",
            (order_id.strip().upper(),),
        ).fetchone()
    return _as_dict(row)


def list_sales_orders(
    db_path: str | Path,
    *,
    customer_user_id: int | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    initialize_sales_db(db_path)
    safe_limit = max(1, min(int(limit), 100))
    with _connect(db_path) as connection:
        if customer_user_id is None:
            rows = connection.execute(
                "SELECT * FROM sales_orders ORDER BY created_at DESC LIMIT ?",
                (safe_limit,),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT * FROM sales_orders
                WHERE customer_user_id = ?
                ORDER BY created_at DESC LIMIT ?
                """,
                (customer_user_id, safe_limit),
            ).fetchall()
    return [dict(row) for row in rows]


def _transition(
    db_path: str | Path,
    order_id: str,
    expected: set[str],
    new_status: str,
    extra: dict[str, str] | None = None,
) -> dict[str, Any]:
    if new_status not in STATUSES:
        raise ValueError("invalid_status")
    initialize_sales_db(db_path)
    with _connect(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT status FROM sales_orders WHERE order_id = ?",
            (order_id.strip().upper(),),
        ).fetchone()
        if row is None:
            raise ValueError("order_not_found")
        if row["status"] not in expected:
            raise ValueError("invalid_order_transition")
        assignments = ["status = ?", "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')"]
        values: list[Any] = [new_status]
        for key, value in (extra or {}).items():
            if key not in {"quote_amount", "quote_currency", "quote_note", "delivery_file_id"}:
                raise ValueError("invalid_order_field")
            assignments.append(f"{key} = ?")
            values.append(value)
        values.append(order_id.strip().upper())
        connection.execute(
            f"UPDATE sales_orders SET {', '.join(assignments)} WHERE order_id = ?",
            values,
        )
        updated = connection.execute(
            "SELECT * FROM sales_orders WHERE order_id = ?",
            (order_id.strip().upper(),),
        ).fetchone()
    return _as_dict(updated) or {}


def set_sales_quote(
    db_path: str | Path,
    order_id: str,
    amount: str,
    currency: str,
    note: str = "",
) -> dict[str, Any]:
    try:
        value = Decimal(str(amount))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("invalid_quote_amount") from exc
    code = str(currency).strip().upper()
    formatted_amount = format(value, "f")
    if (
        not value.is_finite()
        or value <= 0
        or value.adjusted() > 15
        or value.as_tuple().exponent < -4
        or len(formatted_amount) > 24
    ):
        raise ValueError("quote_amount_must_be_positive_and_bounded")
    if not _CURRENCY_RE.fullmatch(code):
        raise ValueError("invalid_currency_code")
    return _transition(
        db_path,
        order_id,
        {"new"},
        "quoted",
        {
            "quote_amount": formatted_amount,
            "quote_currency": code,
            "quote_note": note.strip()[:500],
        },
    )


def accept_sales_quote(db_path: str | Path, order_id: str, customer_user_id: int) -> dict[str, Any]:
    order = get_sales_order(db_path, order_id)
    if order is None or order["customer_user_id"] != customer_user_id:
        raise ValueError("order_not_found")
    return _transition(db_path, order_id, {"quoted"}, "payment_pending")


def mark_sales_paid(
    db_path: str | Path,
    order_id: str,
    *,
    payment_verified: bool,
) -> dict[str, Any]:
    if payment_verified is not True:
        raise ValueError("payment_must_be_verified_before_marking_paid")
    return _transition(db_path, order_id, {"payment_pending"}, "paid")


def mark_sales_started(db_path: str | Path, order_id: str) -> dict[str, Any]:
    initialize_sales_db(db_path)
    normalized_id = order_id.strip().upper()
    with _connect(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT status, work_started_at FROM sales_orders WHERE order_id = ?",
            (normalized_id,),
        ).fetchone()
        if row is None:
            raise ValueError("order_not_found")
        if row["status"] != "paid" or row["work_started_at"] is not None:
            raise ValueError("invalid_order_transition")
        connection.execute(
            """
            UPDATE sales_orders
            SET work_started_at = strftime('%Y-%m-%dT%H:%M:%fZ','now'),
                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
            WHERE order_id = ?
            """,
            (normalized_id,),
        )
        updated = connection.execute(
            "SELECT * FROM sales_orders WHERE order_id = ?", (normalized_id,)
        ).fetchone()
    return _as_dict(updated) or {}


def mark_sales_delivered(
    db_path: str | Path,
    order_id: str,
    *,
    delivery_file_id: str,
) -> dict[str, Any]:
    file_id = delivery_file_id.strip()
    if not file_id:
        raise ValueError("delivery_file_id_required")
    order = get_sales_order(db_path, order_id)
    if order is None:
        raise ValueError("order_not_found")
    if order["status"] != "paid" or not order.get("work_started_at"):
        raise ValueError("work_not_started")
    return _transition(
        db_path,
        order_id,
        {"paid"},
        "delivered",
        {"delivery_file_id": file_id},
    )


def cancel_sales_order(db_path: str | Path, order_id: str) -> dict[str, Any]:
    return _transition(
        db_path, order_id, {"new", "quoted", "payment_pending"}, "cancelled"
    )
