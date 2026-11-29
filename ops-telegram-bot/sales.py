"""Telegram customer sales flow backed by the BONGO SQLite order store.

Public users can browse services and request quotes. Only configured admins can
quote, verify an external payment, cancel, or deliver an order.
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bongo.monetization.services import list_services
from bongo.monetization.store import (
    accept_sales_quote,
    cancel_sales_order,
    create_sales_order,
    list_sales_orders,
    mark_sales_delivered,
    mark_sales_paid,
    mark_sales_started,
    set_sales_quote,
)

log = logging.getLogger("bongo.telegram.sales")
DB_PATH = Path(os.getenv("SALES_DB_PATH", str(ROOT / "data" / "sales.sqlite3")))
PAYMENT_INSTRUCTIONS = os.getenv("SALES_PAYMENT_INSTRUCTIONS", "").strip()
ADMIN_IDS = {
    int(value.strip())
    for value in os.getenv("SALES_ADMIN_USER_IDS", "").split(",")
    if value.strip().isdigit()
}
PENDING_SERVICE: dict[tuple[int, int], str] = {}
STATUS_AR = {
    "new": "طلب جديد",
    "quoted": "بانتظار قبول عرض السعر",
    "payment_pending": "بانتظار التحقق من الدفع",
    "paid": "مدفوع — بانتظار بدء التنفيذ",
    "delivered": "تم التسليم",
    "cancelled": "ملغي",
}


def _admins(allowed_users: set[int] | frozenset[int]) -> set[int]:
    return ADMIN_IDS or set(allowed_users)


async def _send(session, chat_id: int, text: str, markup: dict[str, Any] | None = None):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": str(text)[:3900],
        "disable_web_page_preview": True,
    }
    if markup:
        payload["reply_markup"] = markup
    async with session.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload) as response:
        response.raise_for_status()
        result = await response.json()
        if not result.get("ok"):
            raise RuntimeError("Telegram sendMessage failed")


async def _answer_callback(session, callback_id: str, text: str = "تم"):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    async with session.post(
        f"https://api.telegram.org/bot{token}/answerCallbackQuery",
        json={"callback_query_id": callback_id, "text": text[:180]},
    ) as response:
        response.raise_for_status()


async def _send_document(session, chat_id: int, file_id: str, caption: str):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    async with session.post(
        f"https://api.telegram.org/bot{token}/sendDocument",
        json={"chat_id": chat_id, "document": file_id, "caption": caption[:900]},
    ) as response:
        response.raise_for_status()
        result = await response.json()
        if not result.get("ok"):
            raise RuntimeError("Telegram sendDocument failed")


def _catalog_keyboard() -> dict[str, Any]:
    rows = [
        [{"text": service["name"], "callback_data": "sales|service|" + service["service_id"]}]
        for service in list_services()
    ]
    rows.append([{"text": "طلباتي", "callback_data": "sales|orders"}])
    return {"inline_keyboard": rows}


async def _show_catalog(session, chat_id: int):
    lines = [
        "خدمات العمل الحر — اختر الخدمة لطلب عرض سعر:",
        "",
    ]
    for item in list_services():
        lines.append(f"• {item['name']}: {item['description']}")
        lines.append(f"  التسليم: {item['delivery']}")
    lines.extend(["", "السعر والمدة يحددان بعد مراجعة تفاصيل الطلب. لا يتم تحصيل أي مبلغ داخل البوت حالياً."])
    await _send(session, chat_id, "\n".join(lines), _catalog_keyboard())


def _format_order(order: dict[str, Any]) -> str:
    quote = ""
    if order.get("quote_amount"):
        quote = f"\nالسعر: {order['quote_amount']} {order['quote_currency']}"
    return (
        f"رقم الطلب: {order['order_id']}\n"
        f"الخدمة: {order['service_name']}\n"
        f"الحالة: {('قيد التنفيذ' if order.get('work_started_at') and order['status'] == 'paid' else STATUS_AR.get(order['status'], order['status']))}"
        f"{quote}\n"
        f"التفاصيل: {order['description'][:700]}"
    )


async def _notify_admins(session, admins: set[int], order: dict[str, Any]):
    notice = (
        "طلب خدمة جديد\n"
        f"الرقم: {order['order_id']}\n"
        f"الخدمة: {order['service_name']}\n"
        f"العميل: {order['customer_name']} "
        f"(@{order['customer_username'] or 'بدون اسم مستخدم'})\n"
        f"Telegram user ID: {order['customer_user_id']}\n"
        f"التفاصيل: {order['description']}\n\n"
        f"لتسعير الطلب: /sales_quote {order['order_id']} AMOUNT CURRENCY NOTE\n"
        f"بعد التحقق من الدفع: /sales_paid {order['order_id']} ثم /sales_start {order['order_id']}"
    )
    for admin_id in sorted(admins):
        try:
            await _send(session, admin_id, notice)
        except Exception as exc:
            log.error("Could not notify sales admin: %s", type(exc).__name__)


async def _show_customer_orders(session, user_id: int, chat_id: int):
    orders = list_sales_orders(DB_PATH, customer_user_id=user_id, limit=10)
    if not orders:
        await _send(session, chat_id, "لا توجد طلبات مسجلة لهذا الحساب.")
        return
    await _send(session, chat_id, "\n\n".join(_format_order(item) for item in orders))


async def _handle_admin_command(session, message, user_id: int, chat_id: int, admins: set[int]) -> bool:
    text = (message.get("text") or message.get("caption") or "").strip()
    parts = text.split(maxsplit=4)
    command = parts[0].split("@", 1)[0].lower() if parts else ""

    if command not in {"/sales_orders", "/sales_quote", "/sales_paid", "/sales_start", "/sales_cancel", "/sales_deliver"}:
        return False
    if user_id not in admins:
        await _send(session, chat_id, "هذا الإجراء مخصص لإدارة الطلبات.")
        return True

    try:
        if command == "/sales_orders":
            orders = list_sales_orders(DB_PATH, limit=30)
            await _send(
                session,
                chat_id,
                "\n\n".join(_format_order(item) for item in orders) if orders else "لا توجد طلبات.",
            )
            return True

        if command == "/sales_quote":
            if len(parts) < 4:
                await _send(session, chat_id, "الصيغة: /sales_quote رقم_الطلب المبلغ العملة ملاحظة")
                return True
            note = parts[4] if len(parts) == 5 else ""
            order = set_sales_quote(DB_PATH, parts[1], parts[2], parts[3], note)
            await _send(
                session,
                order["customer_chat_id"],
                f"عرض السعر لطلبك {order['order_id']}: {order['quote_amount']} {order['quote_currency']}\n"
                f"{order['quote_note']}\nلقبول العرض: /accept_quote {order['order_id']}",
            )
            await _send(session, chat_id, "تم إرسال عرض السعر للعميل.")
            return True

        if command == "/sales_paid":
            if len(parts) != 2:
                await _send(session, chat_id, "الصيغة: /sales_paid رقم_الطلب — استخدمه بعد التحقق الفعلي من وصول المبلغ.")
                return True
            order = mark_sales_paid(DB_PATH, parts[1], payment_verified=True)
            await _send(session, order["customer_chat_id"], f"تم تأكيد الدفع يدوياً للطلب {order['order_id']}. سيجري تجهيز التسليم.")
            await _send(session, chat_id, "تم تسجيل الدفع بعد إجراء التأكيد الإداري.")
            return True

        if command == "/sales_start":
            if len(parts) != 2:
                await _send(session, chat_id, "الصيغة: /sales_start رقم_الطلب")
                return True
            order = mark_sales_started(DB_PATH, parts[1])
            await _send(session, order["customer_chat_id"], f"بدأ تنفيذ الخدمة للطلب {order['order_id']}.")
            await _send(session, chat_id, "تم نقل الطلب إلى حالة قيد التنفيذ.")
            return True

        if command == "/sales_cancel":
            if len(parts) != 2:
                await _send(session, chat_id, "الصيغة: /sales_cancel رقم_الطلب")
                return True
            order = cancel_sales_order(DB_PATH, parts[1])
            await _send(session, order["customer_chat_id"], f"تم إلغاء الطلب {order['order_id']}.")
            await _send(session, chat_id, "تم إلغاء الطلب.")
            return True

        if command == "/sales_deliver":
            document = message.get("document") or {}
            if len(parts) != 2 or not document.get("file_id"):
                await _send(session, chat_id, "أرسل الملف كمستند مع تعليق: /sales_deliver رقم_الطلب")
                return True
            from bongo.monetization.store import get_sales_order
            order = get_sales_order(DB_PATH, parts[1])
            if not order or order["status"] != "paid" or not order.get("work_started_at"):
                await _send(session, chat_id, "لا يمكن التسليم: يجب تأكيد الدفع ثم بدء التنفيذ بالأمر /sales_start.")
                return True
            await _send_document(
                session,
                order["customer_chat_id"],
                document["file_id"],
                f"تسليم الخدمة — الطلب {order['order_id']}",
            )
            mark_sales_delivered(DB_PATH, parts[1], delivery_file_id=document["file_id"])
            await _send(session, chat_id, "تم إرسال الملف وتسجيل الطلب كمُسلّم.")
            return True
    except ValueError as exc:
        await _send(session, chat_id, f"تعذر تنفيذ الإجراء: {exc}")
        return True
    except Exception as exc:
        log.error("Sales admin action failed: %s", type(exc).__name__)
        await _send(session, chat_id, "تعذر تنفيذ الإجراء بسبب خطأ داخلي. راجع سجل البوت.")
        return True
    return False


async def handle_sales_update(session, update: dict[str, Any], allowed_users, send_message) -> bool:
    """Return True when this module consumed the Telegram update."""
    callback = update.get("callback_query")
    message = update.get("message") or update.get("edited_message")
    admins = _admins(set(allowed_users))

    if callback:
        user_id = callback.get("from", {}).get("id")
        chat_id = callback.get("message", {}).get("chat", {}).get("id")
        action = callback.get("data", "")
        if not isinstance(user_id, int) or not isinstance(chat_id, int) or not action.startswith("sales|"):
            return False
        chat_type = callback.get("message", {}).get("chat", {}).get("type")
        if chat_type not in (None, "private"):
            await _answer_callback(session, callback["id"], "افتح محادثة خاصة مع البوت لحماية بيانات الطلب")
            return True
        await _answer_callback(session, callback["id"])
        if action == "sales|catalog":
            await _show_catalog(session, chat_id)
            return True
        if action == "sales|orders":
            await _show_customer_orders(session, user_id, chat_id)
            return True
        if action.startswith("sales|service|"):
            service_id = action.split("|", 2)[2]
            service = next((item for item in list_services() if item["service_id"] == service_id), None)
            if not service:
                await _send(session, chat_id, "الخدمة غير متاحة.")
                return True
            PENDING_SERVICE[(user_id, chat_id)] = service_id
            await _send(
                session,
                chat_id,
                f"الخدمة المختارة: {service['name']}\nأرسل الآن وصف المطلوب، حجم الملفات أو عدد الصفحات، والموعد المطلوب. لا ترسل كلمات مرور أو بيانات دفع.",
            )
            return True
        return True

    if not message:
        return False
    user_id = message.get("from", {}).get("id")
    chat_id = message.get("chat", {}).get("id")
    if not isinstance(user_id, int) or not isinstance(chat_id, int):
        return False

    text = (message.get("text") or message.get("caption") or "").strip()
    command = text.split(maxsplit=1)[0].split("@", 1)[0].lower() if text else ""
    chat_type = message.get("chat", {}).get("type")
    if chat_type not in (None, "private") and (
        command in {"/start", "/help", "/menu", "/services", "/catalog", "/myorders", "/accept_quote"}
        or (user_id, chat_id) in PENDING_SERVICE
    ):
        await _send(session, chat_id, "لخصوصية الطلبات، افتح محادثة خاصة مع البوت ثم استخدم /services.")
        return True

    if command in {"/start", "/help", "/menu"} and user_id not in admins:
        await _show_catalog(session, chat_id)
        return True
    if command in {"/services", "/catalog"}:
        await _show_catalog(session, chat_id)
        return True
    if command == "/myorders":
        await _show_customer_orders(session, user_id, chat_id)
        return True
    if command == "/accept_quote":
        parts = text.split()
        if len(parts) != 2:
            await _send(session, chat_id, "الصيغة: /accept_quote رقم_الطلب")
            return True
        try:
            order = accept_sales_quote(DB_PATH, parts[1], user_id)
            instructions = PAYMENT_INSTRUCTIONS or "ستتواصل الإدارة معك لتحديد طريقة الدفع المتاحة."
            await _send(
                session,
                chat_id,
                f"تم قبول عرض السعر للطلب {order['order_id']} بقيمة {order['quote_amount']} {order['quote_currency']}.\n"
                f"طريقة الدفع: {instructions}\n"
                "لا ترسل بيانات بطاقتك أو كلمات المرور داخل تيليغرام.",
            )
        except ValueError as exc:
            await _send(session, chat_id, f"تعذر قبول العرض: {exc}")
        return True

    if await _handle_admin_command(session, message, user_id, chat_id, admins):
        return True

    pending_key = (user_id, chat_id)
    service_id = PENDING_SERVICE.get(pending_key)
    if service_id and text and not text.startswith("/"):
        customer = message.get("from", {})
        try:
            order = create_sales_order(
                DB_PATH,
                service_id=service_id,
                customer_user_id=user_id,
                customer_chat_id=chat_id,
                customer_name=" ".join(
                    part for part in (customer.get("first_name", ""), customer.get("last_name", "")) if part
                ) or "عميل",
                customer_username=customer.get("username", ""),
                description=text,
                idempotency_key=str(update.get("update_id", "")) or None,
            )
            PENDING_SERVICE.pop(pending_key, None)
            await _send(session, chat_id, f"تم تسجيل طلبك برقم {order['order_id']}.\nالحالة: طلب جديد — بانتظار مراجعة التفاصيل وإرسال عرض السعر.\nلم يتم تحصيل أي مبلغ.")
            await _notify_admins(session, admins, order)
        except ValueError as exc:
            await _send(session, chat_id, f"تعذر تسجيل الطلب: {exc}")
        return True

    return False
