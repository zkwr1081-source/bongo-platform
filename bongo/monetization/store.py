"""Durable SQLite order workflow for quote-based service sales."""

from __future__ import annotations

import json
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
            CREATE TABLE IF NOT EXISTS sales_conversations (
                customer_user_id INTEGER PRIMARY KEY,
                history_json TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS sales_customer_preferences (
                customer_user_id INTEGER PRIMARY KEY,
                language TEXT NOT NULL DEFAULT 'ar' CHECK (language IN ('ar', 'en')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS sales_workflow_tasks (
                task_id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id TEXT NOT NULL,
                stage TEXT NOT NULL,
                agent_role TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('queued', 'active', 'completed', 'blocked')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                UNIQUE(order_id, stage)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS sales_pending_services (
                customer_user_id INTEGER PRIMARY KEY,
                chat_id INTEGER NOT NULL,
                service_id TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
            )
            """
        )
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
                payment_reference TEXT,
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
        if "payment_reference" not in columns:
            connection.execute("ALTER TABLE sales_orders ADD COLUMN payment_reference TEXT")
        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_sales_payment_reference "
            "ON sales_orders(payment_reference) WHERE payment_reference IS NOT NULL"
        )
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


def get_customer_language(db_path: str | Path, customer_user_id: int) -> str:
    initialize_sales_db(db_path)
    with _connect(db_path) as connection:
        row = connection.execute(
            "SELECT language FROM sales_customer_preferences WHERE customer_user_id = ?",
            (customer_user_id,),
        ).fetchone()
    return row["language"] if row else "ar"


def set_customer_language(db_path: str | Path, customer_user_id: int, language: str) -> str:
    language = str(language).strip().lower()
    if not isinstance(customer_user_id, int) or customer_user_id <= 0:
        raise ValueError("invalid_customer_identity")
    if language not in {"ar", "en"}:
        raise ValueError("unsupported_language")
    initialize_sales_db(db_path)
    with _connect(db_path) as connection:
        connection.execute(
            """INSERT INTO sales_customer_preferences(customer_user_id, language)
               VALUES (?, ?)
               ON CONFLICT(customer_user_id) DO UPDATE SET
               language=excluded.language,
               updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')""",
            (customer_user_id, language),
        )
    return language


def set_pending_service(
    db_path: str | Path, customer_user_id: int, chat_id: int, service_id: str
) -> None:
    if not isinstance(customer_user_id, int) or customer_user_id <= 0:
        raise ValueError("invalid_customer_identity")
    if not isinstance(chat_id, int) or chat_id <= 0 or not service_id:
        raise ValueError("invalid_pending_service")
    if get_service(service_id) is None:
        raise ValueError("unknown_service")
    initialize_sales_db(db_path)
    with _connect(db_path) as connection:
        connection.execute(
            """
            INSERT INTO sales_pending_services(customer_user_id, chat_id, service_id)
            VALUES (?, ?, ?)
            ON CONFLICT(customer_user_id) DO UPDATE SET
                chat_id=excluded.chat_id,
                service_id=excluded.service_id,
                updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
            """,
            (customer_user_id, chat_id, service_id),
        )


def get_pending_service(
    db_path: str | Path, customer_user_id: int, chat_id: int
) -> str | None:
    initialize_sales_db(db_path)
    with _connect(db_path) as connection:
        row = connection.execute(
            "SELECT service_id FROM sales_pending_services WHERE customer_user_id = ? AND chat_id = ?",
            (customer_user_id, chat_id),
        ).fetchone()
    return row["service_id"] if row else None


def clear_pending_service(db_path: str | Path, customer_user_id: int) -> None:
    initialize_sales_db(db_path)
    with _connect(db_path) as connection:
        connection.execute(
            "DELETE FROM sales_pending_services WHERE customer_user_id = ?",
            (customer_user_id,),
        )


def _as_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def get_sales_conversation(
    db_path: str | Path, customer_user_id: int, *, limit: int = 12
) -> list[dict[str, str]]:
    initialize_sales_db(db_path)
    with _connect(db_path) as connection:
        row = connection.execute(
            "SELECT history_json FROM sales_conversations WHERE customer_user_id = ?",
            (customer_user_id,),
        ).fetchone()
    if row is None:
        return []
    try:
        history = json.loads(row["history_json"])
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(history, list):
        return []
    valid = [
        {"role": item["role"], "content": item["content"]}
        for item in history
        if isinstance(item, dict)
        and item.get("role") in {"user", "assistant"}
        and isinstance(item.get("content"), str)
    ]
    return valid[-max(2, min(int(limit), 24)):]


def save_sales_conversation(
    db_path: str | Path, customer_user_id: int, history: list[dict[str, str]]
) -> None:
    if not isinstance(customer_user_id, int) or customer_user_id <= 0:
        raise ValueError("invalid_customer_identity")
    clean = [
        {"role": item["role"], "content": item["content"][:4000]}
        for item in history[-12:]
        if isinstance(item, dict)
        and item.get("role") in {"user", "assistant"}
        and isinstance(item.get("content"), str)
    ]
    payload = json.dumps(clean, ensure_ascii=False, separators=(",", ":"))
    initialize_sales_db(db_path)
    with _connect(db_path) as connection:
        connection.execute(
            """
            INSERT INTO sales_conversations(customer_user_id, history_json)
            VALUES (?, ?)
            ON CONFLICT(customer_user_id) DO UPDATE SET
                history_json = excluded.history_json,
                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
            """,
            (customer_user_id, payload),
        )


def clear_sales_conversation(db_path: str | Path, customer_user_id: int) -> None:
    initialize_sales_db(db_path)
    with _connect(db_path) as connection:
        connection.execute(
            "DELETE FROM sales_conversations WHERE customer_user_id = ?",
            (customer_user_id,),
        )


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
        connection.execute(
            """INSERT OR IGNORE INTO sales_workflow_tasks
               (order_id, stage, agent_role, status)
               VALUES (?, 'intake_review', 'product_analyst', 'queued')""",
            (row["order_id"],),
        )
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
                "SELECT * FROM sales_orders ORDER BY created_at DESC, order_id DESC LIMIT ?",
                (safe_limit,),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT * FROM sales_orders
                WHERE customer_user_id = ?
                ORDER BY created_at DESC, order_id DESC LIMIT ?
                """,
                (customer_user_id, safe_limit),
            ).fetchall()
    return [dict(row) for row in rows]


def update_workflow_task(db_path: str | Path, order_id: str, stage: str, status: str) -> None:
    allowed_stages = {
        "intake_review", "quote_review", "implementation", "quality_review"
    }
    if stage not in allowed_stages:
        raise ValueError("invalid_workflow_stage")
    if status not in {"queued", "active", "completed", "blocked"}:
        raise ValueError("invalid_workflow_status")
    initialize_sales_db(db_path)
    with _connect(db_path) as connection:
        cursor = connection.execute(
            """UPDATE sales_workflow_tasks SET status = ?,
               updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
               WHERE order_id = ? AND stage = ?""",
            (status, order_id.strip().upper(), stage),
        )
        if cursor.rowcount != 1:
            raise ValueError("workflow_task_not_found")


def list_workflow_tasks(db_path: str | Path, *, open_only: bool = True) -> list[dict[str, Any]]:
    initialize_sales_db(db_path)
    with _connect(db_path) as connection:
        if open_only:
            rows = connection.execute(
                """SELECT * FROM sales_workflow_tasks
                   WHERE status IN ('queued','active','blocked')
                   ORDER BY updated_at ASC LIMIT 100"""
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM sales_workflow_tasks ORDER BY task_id DESC LIMIT 200"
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
            if key not in {"quote_amount", "quote_currency", "quote_note", "delivery_file_id", "payment_reference"}:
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
    order = _transition(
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
    update_workflow_task(db_path, order_id, "intake_review", "completed")
    with _connect(db_path) as connection:
        connection.execute(
            """INSERT OR IGNORE INTO sales_workflow_tasks
               (order_id, stage, agent_role, status)
               VALUES (?, 'quote_review', 'business_analyst', 'completed')""",
            (order_id.strip().upper(),),
        )
    return order


def accept_sales_quote(db_path: str | Path, order_id: str, customer_user_id: int) -> dict[str, Any]:
    order = get_sales_order(db_path, order_id)
    if order is None or order["customer_user_id"] != customer_user_id:
        raise ValueError("order_not_found")
    payment_reference = "PAY-" + uuid4().hex[:16].upper()
    return _transition(
        db_path,
        order_id,
        {"quoted"},
        "payment_pending",
        {"payment_reference": payment_reference},
    )


def mark_sales_paid(
    db_path: str | Path,
    order_id: str,
    *,
    payment_verified: bool,
) -> dict[str, Any]:
    if payment_verified is not True:
        raise ValueError("payment_must_be_verified_before_marking_paid")
    order = _transition(db_path, order_id, {"payment_pending"}, "paid")
    with _connect(db_path) as connection:
        connection.execute(
            """INSERT OR IGNORE INTO sales_workflow_tasks
               (order_id, stage, agent_role, status)
               VALUES (?, 'implementation', 'implementation_engineer', 'queued')""",
            (order_id.strip().upper(),),
        )
    return order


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
        connection.execute(
            """UPDATE sales_workflow_tasks SET status='active',
               updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
               WHERE order_id=? AND stage='implementation'""",
            (normalized_id,),
        )
        connection.execute(
            """INSERT OR IGNORE INTO sales_workflow_tasks
               (order_id, stage, agent_role, status)
               VALUES (?, 'quality_review', 'quality_engineer', 'queued')""",
            (normalized_id,),
        )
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
    delivered = _transition(
        db_path,
        order_id,
        {"paid"},
        "delivered",
        {"delivery_file_id": file_id},
    )
    update_workflow_task(db_path, order_id, "implementation", "completed")
    update_workflow_task(db_path, order_id, "quality_review", "completed")
    return delivered


def cancel_sales_order(db_path: str | Path, order_id: str) -> dict[str, Any]:
    return _transition(
        db_path, order_id, {"new", "quoted", "payment_pending"}, "cancelled"
    )
