"""Telegram customer sales flow backed by the BONGO SQLite order store.

Public users can browse services and request quotes. Only configured admins can
quote, verify an external payment, cancel, or deliver an order.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if (
    not os.getenv("NEXORA_PROVIDER")
    and os.getenv("GROQ_API_KEY")
    and os.getenv("GROQ_MODEL")
):
    os.environ["NEXORA_PROVIDER"] = "groq"
    os.environ["NEXORA_MODEL"] = os.environ["GROQ_MODEL"]

from nexora_model_adapter import ModelConfigurationError, ModelRequestError, customer_chat
from bongo import create_runtime
from bongo.monetization.services import list_services
from bongo.monetization.store import (
    accept_sales_quote,
    cancel_sales_order,
    create_sales_order,
    clear_sales_conversation,
    get_sales_conversation,
    get_customer_language,
    set_customer_language,
    get_pending_service,
    set_pending_service,
    clear_pending_service,
    update_workflow_task,
    list_workflow_tasks,
    list_sales_orders,
    save_sales_conversation,
    mark_sales_delivered,
    mark_sales_paid,
    mark_sales_started,
    set_sales_quote,
)

log = logging.getLogger("bongo.telegram.sales")
DB_PATH = Path(os.getenv("SALES_DB_PATH") or str(ROOT / "data" / "sales.sqlite3"))
PAYMENT_INSTRUCTIONS = os.getenv("SALES_PAYMENT_INSTRUCTIONS", "").strip()
PAYMENT_WALLETS = {
    "ETH": os.getenv("SALES_ETH_ADDRESS", "").strip(),
    "USDT_ERC20": os.getenv("SALES_USDT_ERC20_ADDRESS", "").strip(),
    "BTC": os.getenv("SALES_BTC_ADDRESS", "").strip(),
    "SHAM_CASH": os.getenv("SALES_SHAM_CASH_ID", "").strip(),
}
PLATFORM_RUNTIME = create_runtime()
PUBLIC_TOOL_IDS = {
    "text.normalize_arabic",
    "text.word_count",
    "data.json_validate",
    "data.csv_profile",
    "text.extract_emails",
    "security.sha256_text",
    "text.slugify",
}
ADMIN_IDS = {
    int(value.strip())
    for value in os.getenv("SALES_ADMIN_USER_IDS", "").split(",")
    if value.strip().isdigit()
}
CHAT_LOCKS: dict[int, asyncio.Lock] = {}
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


def _payment_methods_text(payment_reference: str, language: str = "ar") -> str:
    configured = {
        "ETH": PAYMENT_WALLETS["ETH"] or ("not configured" if language == "en" else "غير مهيأ"),
        "USDT_ERC20": PAYMENT_WALLETS["USDT_ERC20"] or ("not configured" if language == "en" else "غير مهيأ"),
        "BTC": PAYMENT_WALLETS["BTC"] or ("not configured" if language == "en" else "غير مهيأ"),
        "SHAM_CASH": PAYMENT_WALLETS["SHAM_CASH"] or ("not configured" if language == "en" else "غير مهيأ"),
    }
    if language == "en":
        rows = [
            "PAYMENT DETAILS",
            f"ETH — Ethereum Mainnet: {configured['ETH']}",
            f"USDT — ERC-20 only: {configured['USDT_ERC20']}",
            f"BTC — Bitcoin Mainnet: {configured['BTC']}",
            f"Sham Cash: {configured['SHAM_CASH']}",
            f"Payment reference: {payment_reference}",
            "Do not transfer funds while a payment method is marked not configured.",
            "Never share private keys, recovery phrases, passwords, or verification codes.",
            "The order remains unpaid until the incoming transfer is independently verified.",
        ]
        if PAYMENT_INSTRUCTIONS:
            rows.insert(1, PAYMENT_INSTRUCTIONS)
        return "\n".join(rows)
    rows = [
        "بيانات الدفع:",
        f"ETH — Ethereum Mainnet: {configured['ETH']}",
        f"USDT — شبكة ERC-20 فقط: {configured['USDT_ERC20']}",
        f"BTC — Bitcoin Mainnet: {configured['BTC']}",
        f"شام كاش: {configured['SHAM_CASH']}",
        f"كود الدفع المرجعي: {payment_reference}",
        "لا تحوّل أي مبلغ إذا كانت وسيلة الدفع تظهر «غير مهيأ».",
        "لا تشارك المفتاح الخاص أو عبارة الاسترداد أو كلمات المرور أو رموز التحقق.",
        "يبقى الطلب غير مدفوع حتى التحقق الفعلي من وصول التحويل.",
    ]
    if PAYMENT_INSTRUCTIONS:
        rows.insert(1, PAYMENT_INSTRUCTIONS)
    return "\n".join(rows)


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


async def _copy_message(session, chat_id: int, from_chat_id: int, message_id: int):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    async with session.post(
        f"https://api.telegram.org/bot{token}/copyMessage",
        json={"chat_id": chat_id, "from_chat_id": from_chat_id, "message_id": message_id},
    ) as response:
        response.raise_for_status()
        result = await response.json()
        if not result.get("ok"):
            raise RuntimeError("Telegram copyMessage failed")


async def _send_chunks(session, chat_id: int, text: str, limit: int = 3800):
    chunk = ""
    for line in str(text).splitlines():
        while len(line) > limit:
            if chunk:
                await _send(session, chat_id, chunk)
                chunk = ""
            await _send(session, chat_id, line[:limit])
            line = line[limit:]
        candidate = line if not chunk else chunk + "\n" + line
        if len(candidate) > limit and chunk:
            await _send(session, chat_id, chunk)
            chunk = line
        else:
            chunk = candidate
    if chunk:
        await _send(session, chat_id, chunk)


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


TEXT = {
    "ar": {
        "orders": "▤ طلباتي",
        "assistant": "◈ المساعد", "howto": "؟ حالة الخدمات",
        "language": "文 English", "home": "⌂ القائمة الرئيسية",
        "catalog_title": "خدمات المنصة المتاحة — اختر خدمة لطلب عرض سعر:",
        "howto_text": "الخدمات المعروضة مرتبطة بوظائف منفذة ومختبرة في محرك المنصة.\n"
                      "اختر الخدمة من «الخدمات» ثم أرسل وصفاً واضحاً أو مرفقاً.\n"
                      "يحدد السعر والمدة بعد مراجعة نطاق العمل، ولا يُسجل الدفع إلا بعد التحقق الفعلي.",
        "service_prompt": "الخدمة المختارة: {name}\n\nأرسل تفاصيلك وفق النموذج التالي (انسخ وعدّل):\n"
                          "المطلوب: ...\nالحجم/العدد: ...\nالملفات أو الصيغة الحالية: ...\n"
                          "النتيجة المطلوبة: ...\nالموعد المناسب: ...\n"
                          "لا ترسل كلمات مرور أو رموز تحقق.",
        "cancel": "إلغاء اختيار الخدمة", "back": "عرض الخدمات",
        "language_changed": "تم تغيير اللغة إلى العربية.",
        "no_orders": "لا توجد طلبات مسجلة. افتح «الخدمات» لبدء طلب جديد.",
    },
    "en": {
        "orders": "▤ My orders",
        "assistant": "◈ Assistant", "howto": "? Service status",
        "language": "文 العربية", "home": "⌂ Main menu",
        "catalog_title": "Available platform services — choose one to request a quote:",
        "howto_text": "The listed services are connected to implemented platform operations.\n"
                      "Choose a service, then submit a clear description or an attachment.\n"
                      "Price and delivery time are quoted after scope review; payment is recorded only after verification.",
        "service_prompt": "Selected service: {name}\n\nCopy and complete this request: \n"
                          "What you need: ...\nQuantity / size: ...\nCurrent files or format: ...\n"
                          "Expected result: ...\nDeadline: ...\n"
                          "Never send passwords or verification codes.",
        "cancel": "Cancel service selection", "back": "Browse services",
        "language_changed": "Language changed to English.",
        "no_orders": "No orders yet. Open “Services” to start a request.",
    },
}


def _main_keyboard(language: str = "ar") -> dict[str, Any]:
    t = TEXT.get(language, TEXT["ar"])
    return {"inline_keyboard": [
        [{"text": ("▣ الخدمات" if language == "ar" else "▣ Services"), "callback_data": "sales|catalog"}],
        [{"text": ("⌘ أدوات المنصة" if language == "ar" else "⌘ Platform tools"), "callback_data": "sales|tools"}],
        [{"text": t["orders"], "callback_data": "sales|orders"}],
        [{"text": t["assistant"], "callback_data": "sales|assistant"}],
        [
            {"text": t["howto"], "callback_data": "sales|howto"},
            {"text": t["language"], "callback_data": "sales|language"},
        ],
    ]}


def _catalog_keyboard(language: str = "ar") -> dict[str, Any]:
    t = TEXT.get(language, TEXT["ar"])
    rows = [
        [{"text": item["name"], "callback_data": "sales|service|" + item["service_id"]}]
        for item in list_services()
    ]
    rows.extend([
        [{"text": t["home"], "callback_data": "sales|home"}],
        [{"text": t["orders"], "callback_data": "sales|orders"}],
    ])
    return {"inline_keyboard": rows}


def _service_prompt_keyboard(language: str = "ar") -> dict[str, Any]:
    t = TEXT.get(language, TEXT["ar"])
    return {"inline_keyboard": [
        [{"text": "× " + t["cancel"], "callback_data": "sales|cancel_service"}],
        [{"text": "← " + t["back"], "callback_data": "sales|catalog"}],
    ]}


async def _show_catalog(session, chat_id: int, language: str = "ar"):
    items = list_services()
    lines = [TEXT[language]["catalog_title"], ""]
    for item in items:
        lines.append(f"• {item['name']}: {item['description']}")
        lines.append(f"  {('التسليم' if language == 'ar' else 'Delivery')}: {item['delivery']}")
    lines.extend([
        "",
        ("السعر والمدة يحددان بعد مراجعة التفاصيل." if language == "ar" else
         "Price and delivery time are set after reviewing the scope."),
        ("اختر الخدمة من الأزرار أدناه." if language == "ar" else
         "Select a service using the buttons below."),
    ])
    await _send(session, chat_id, "\n".join(lines), _catalog_keyboard(language))


def _tools_text(language: str = "ar") -> str:
    rows = [
        f"• {name} — {PLATFORM_RUNTIME.registry.get(name).description}"
        for name in sorted(PUBLIC_TOOL_IDS)
        if PLATFORM_RUNTIME.registry.get(name)
    ]
    title = "Available tools:\n" if language == "en" else "أدوات المنصة المتاحة:\n"
    usage = (
        '\nRun: /run SERVICE_ID {"text":"your text"}'
        if language == "en" else
        '\nالتنفيذ: /run SERVICE_ID {"text":"النص"}'
    )
    return title + "\n".join(rows) + usage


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
    language = get_customer_language(DB_PATH, user_id)
    orders = list_sales_orders(DB_PATH, customer_user_id=user_id, limit=10)
    if not orders:
        await _send(session, chat_id, TEXT[language]["no_orders"], _main_keyboard(language))
        return
    if language == "en":
        body = "\n\n".join(
            f"Order: {o['order_id']}\nService: {o['service_name']}\nStatus: {o['status']}\nDetails: {o['description'][:500]}"
            for o in orders
        )
        heading = "Your orders\n\n"
    else:
        body = "\n\n".join(_format_order(item) for item in orders)
        heading = "طلباتك الأخيرة\n\n"
    await _send_chunks(session, chat_id, heading + body)


async def _handle_admin_command(session, message, user_id: int, chat_id: int, admins: set[int]) -> bool:
    text = (message.get("text") or message.get("caption") or "").strip()
    parts = text.split(maxsplit=4)
    command = parts[0].split("@", 1)[0].lower() if parts else ""

    if command not in {"/sales_orders", "/sales_quote", "/sales_paid", "/sales_start", "/sales_cancel", "/sales_deliver", "/sales_reply", "/sales_agents", "/sales_task"}:
        return False
    if user_id not in admins:
        await _send(session, chat_id, "هذا الإجراء مخصص لإدارة الطلبات.")
        return True

    try:
        if command == "/sales_agents":
            tasks = list_workflow_tasks(DB_PATH, open_only=True)
            role_names = {
                "product_analyst": "محلل الطلبات",
                "business_analyst": "محلل الأعمال والتسعير",
                "implementation_engineer": "مهندس التنفيذ",
                "quality_engineer": "مراجع الجودة",
            }
            state_names = {"queued": "بانتظار العمل", "active": "قيد العمل", "blocked": "متوقف", "completed": "مكتمل"}
            lines = ["فريق إدارة سير العمل — إسناد ومتابعة"]
            if not tasks:
                lines.append("لا توجد مهام مفتوحة حالياً.")
            for task in tasks:
                lines.append(
                    f"طلب {task['order_id']} | {role_names.get(task['agent_role'], task['agent_role'])} "
                    f"| {task['stage']} | {state_names.get(task['status'], task['status'])}"
                )
            lines.append("")
            lines.append("الوكلاء يحددون المسؤولية والمرحلة؛ التنفيذ ومراجعة الملفات والقرارات المالية بإشراف الإدارة.")
            await _send_chunks(session, chat_id, "\n".join(lines))
            return True

        if command == "/sales_task":
            if len(parts) != 4:
                await _send(session, chat_id, "الصيغة: /sales_task ORDER_ID STAGE queued|active|blocked|completed")
                return True
            update_workflow_task(DB_PATH, parts[1], parts[2], parts[3])
            await _send(session, chat_id, "تم تحديث حالة المهمة في سجل سير العمل.")
            return True

        if command == "/sales_orders":
            orders = list_sales_orders(DB_PATH, limit=30)
            report = (
                "\n\n".join(f"▼ {index}.\n{_format_order(item)}" for index, item in enumerate(orders, 1))
                if orders else "لا توجد طلبات."
            )
            await _send_chunks(session, chat_id, "الطلبات — الأحدث أولاً\n\n" + report)
            return True

        if command == "/sales_quote":
            if len(parts) < 4:
                await _send(session, chat_id, "الصيغة: /sales_quote رقم_الطلب المبلغ العملة ملاحظة")
                return True
            note = parts[4] if len(parts) == 5 else ""
            order = set_sales_quote(DB_PATH, parts[1], parts[2], parts[3], note)
            customer_language = get_customer_language(DB_PATH, order["customer_user_id"])
            quote_text = (
                f"Quote for order {order['order_id']}: {order['quote_amount']} {order['quote_currency']}\n"
                f"{order['quote_note']}\nReview the amount and currency, then accept if you agree."
                if customer_language == "en" else
                f"عرض السعر لطلبك {order['order_id']}: {order['quote_amount']} {order['quote_currency']}\n"
                f"{order['quote_note']}\nراجع المبلغ والعملة والملاحظة، ثم اضغط قبول إذا وافقت."
            )
            buttons = (
                {"inline_keyboard": [
                    [{"text": "Accept quote", "callback_data": "sales|accept|" + order["order_id"]}],
                    [{"text": "Ask a question", "callback_data": "sales|assistant"}],
                ]}
                if customer_language == "en" else
                {"inline_keyboard": [
                    [{"text": "✓ قبول عرض السعر", "callback_data": "sales|accept|" + order["order_id"]}],
                    [{"text": "؟ الاستفسار قبل القبول", "callback_data": "sales|assistant"}],
                ]}
            )
            await _send(session, order["customer_chat_id"], quote_text, buttons)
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

        if command == "/sales_reply":
            if len(parts) < 3:
                await _send(session, chat_id, "الصيغة: /sales_reply رقم_الطلب نص_الرد")
                return True
            from bongo.monetization.store import get_sales_order
            order = get_sales_order(DB_PATH, parts[1])
            if not order:
                await _send(session, chat_id, "الطلب غير موجود.")
                return True
            reply_text = text.split(maxsplit=2)[2]
            await _send(session, order["customer_chat_id"], f"رسالة من فريق الخدمة — الطلب {order['order_id']}:\n{reply_text}")
            await _send(session, chat_id, "تم إرسال الرد إلى العميل.")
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


async def _customer_assistant_reply(session, user_id: int, chat_id: int, text: str, language: str = "ar"):
    lock = CHAT_LOCKS.setdefault(user_id, asyncio.Lock())
    async with lock:
        history = get_sales_conversation(DB_PATH, user_id, limit=10)
        orders = list_sales_orders(DB_PATH, customer_user_id=user_id, limit=3)
        order_context = "\n".join(
            f"- {item['order_id']}: {item['service_name']} / "
            f"{STATUS_AR.get(item['status'], item['status'])}"
            for item in orders
        ) or "لا توجد طلبات مسجلة."
        catalog = "; ".join(item["name"] for item in list_services())
        system = (
            "You are a customer service assistant. Reply in concise, clear English. "
            "Ask one question at a time. Help customers use the available platform services: " + catalog + ". "
            "Never invent prices, delivery dates, policies or order status. "
            "Never claim a file was analyzed unless the platform operation actually returned a result. "
            "Never confirm payment, work or delivery. Never request passwords, private keys, verification codes or card data. "
            if language == "en" else
            "أنت مساعد خدمة العملاء العربي. تحدث بوضوح واختصار واسأل سؤالاً واحداً كل مرة. "
            "ساعد العميل في استخدام الخدمات المتاحة: " + catalog + ". "
            "لا تخترع أسعاراً أو مواعيد أو سياسات أو حالة تنفيذ. "
            "لا تدّعِ تحليل ملف إلا إذا أعادت وظيفة المنصة نتيجة فعلية. "
            "لا تؤكد الدفع أو التنفيذ أو التسليم. لا تطلب كلمات مرور أو مفاتيح خاصة أو رموز تحقق أو بيانات بطاقات. "
        ) + ("Customer's recent orders only:\n" if language == "en" else "بيانات طلبات هذا العميل فقط:\n") + order_context
        messages = [{"role": "system", "content": system}, *history[-10:]]
        messages.append({"role": "user", "content": text[:3500]})
        reply = await customer_chat(messages)
        history.extend([
            {"role": "user", "content": text[:3500]},
            {"role": "assistant", "content": reply[:3500]},
        ])
        save_sales_conversation(DB_PATH, user_id, history)
        await _send(session, chat_id, reply)


async def _handle_customer_media(session, message, user_id: int, chat_id: int, admins: set[int], update_id: int | None = None):
    message_id = message.get("message_id")
    chat_type = message.get("chat", {}).get("type")
    media_keys = ("document", "photo", "voice", "audio", "video", "video_note", "animation")
    if chat_type != "private" or not isinstance(message_id, int):
        await _send(session, chat_id, "أرسل الملفات في محادثة خاصة مع البوت.")
        return
    if not any(message.get(key) for key in media_keys):
        return
    sender = message.get("from", {})
    pending_service_id = get_pending_service(DB_PATH, user_id, chat_id)
    linked_order = None
    if pending_service_id:
        media_caption = (message.get("caption") or "").strip()
        details = (
            "طلب مرفق من العميل. "
            f"نوع المرفق: {next((key for key in media_keys if message.get(key)), 'unknown')}. "
            f"معرّف رسالة تيليغرام: {message_id}. "
            f"تعليق العميل: {media_caption or 'لم يضف تعليقاً'}"
        )
        linked_order = create_sales_order(
            DB_PATH,
            service_id=pending_service_id,
            customer_user_id=user_id,
            customer_chat_id=chat_id,
            customer_name=" ".join(
                part for part in (sender.get("first_name", ""), sender.get("last_name", "")) if part
            ) or "عميل",
            customer_username=sender.get("username", ""),
            description=details[:2000],
            idempotency_key=str(update_id) if update_id is not None else None,
        )
        clear_pending_service(DB_PATH, user_id)
    label = " ".join(
        part for part in (sender.get("first_name", ""), sender.get("last_name", "")) if part
    ) or "عميل"
    notice = "\n".join([
        (("مرفق مرتبط بالطلب " + linked_order["order_id"]) if linked_order else "مرفق وارد من عميل"),
        f"العميل: {label}",
        f"Telegram user ID: {user_id}",
        f"Message ID: {message_id}",
        f"تعليق العميل: {(message.get('caption') or 'بدون تعليق')[:700]}",
        "لم يتم تحليل محتوى الملف آلياً؛ تمت إحالته للفريق للمراجعة.",
    ])
    delivered_to_admin = 0
    for admin_id in sorted(admins):
        try:
            await _send(session, admin_id, notice)
            await _copy_message(session, admin_id, chat_id, message_id)
            delivered_to_admin += 1
        except Exception as exc:
            log.error("Customer attachment forwarding failed: %s", type(exc).__name__)
    if delivered_to_admin:
        language = get_customer_language(DB_PATH, user_id)
        if linked_order:
            confirmation = (
                f"Your request {linked_order['order_id']} was registered and the attachment was forwarded for manual review."
                if language == "en" else
                f"تم تسجيل طلبك رقم {linked_order['order_id']} وإحالة المرفق إلى الفريق للمراجعة اليدوية."
            )
        else:
            confirmation = (
                "Your attachment was forwarded. Use /services to link it to a formal order."
                if language == "en" else
                "تم استلام المرفق وإحالته للفريق. اختر خدمة من /services لربطه بطلب رسمي."
            )
        await _send(session, chat_id, confirmation, _main_keyboard(language))
    else:
        await _send(session, chat_id, "تعذر إحالة الملف حالياً. أعد المحاولة لاحقاً أو أرسل رسالة نصية.")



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
        if chat_type != "private":
            await _answer_callback(session, callback["id"], "استخدم المحادثة الخاصة مع البوت لحماية بيانات الطلب")
            return True
        await _answer_callback(session, callback["id"])
        language = get_customer_language(DB_PATH, user_id)
        if action == "sales|language":
            language = set_customer_language(DB_PATH, user_id, "en" if language == "ar" else "ar")
            message_text = TEXT[language]["language_changed"]
            await _send(session, chat_id, message_text, _main_keyboard(language))
            return True
        if action == "sales|assistant":
            await _send(
                session,
                chat_id,
                ("Assistant\nAsk about available services, how to use the tools, or track an existing order."
                 if language == "en" else
                 "المساعد\nيمكنك الاستفسار عن الخدمات المتاحة وطريقة استخدام أدوات المنصة أو متابعة طلب سابق."),
                _main_keyboard(language),
            )
            return True
        if action == "sales|home":
            clear_pending_service(DB_PATH, user_id)
            await _send(session, chat_id, ("Main menu" if language == "en" else "القائمة الرئيسية"), _main_keyboard(language))
            return True
        if action == "sales|howto":
            await _send(
                session,
                chat_id,
                TEXT[language]["howto_text"],
                _main_keyboard(language),
            )
            return True
        if action == "sales|cancel_service":
            clear_pending_service(DB_PATH, user_id)
            await _send(session, chat_id, ("Service selection cancelled. No order was created." if language == "en" else "تم إلغاء اختيار الخدمة. لم يُنشأ طلب."), _main_keyboard(language))
            return True
        if action == "sales|catalog":
            clear_pending_service(DB_PATH, user_id)
            await _show_catalog(session, chat_id, language)
            return True
        if action == "sales|tools":
            await _send_chunks(session, chat_id, _tools_text(language), limit=3800)
            return True
        if action == "sales|orders":
            await _show_customer_orders(session, user_id, chat_id)
            return True
        if action.startswith("sales|accept|"):
            order_id = action.split("|", 2)[2]
            try:
                order = accept_sales_quote(DB_PATH, order_id, user_id)
                await _send(
                    session,
                    chat_id,
                    f"تم قبول عرض السعر للطلب {order['order_id']} بقيمة {order['quote_amount']} {order['quote_currency']}.\n"
                    f"{_payment_methods_text(order['payment_reference'], language)}",
                    _main_keyboard(language),
                )
            except ValueError as exc:
                await _send(session, chat_id, (f"Could not accept quote: {exc}" if language == "en" else f"تعذر قبول العرض: {exc}"), _main_keyboard(language))
            return True
        if action.startswith("sales|service|"):
            service_id = action.split("|", 2)[2]
            service = next((item for item in list_services() if item["service_id"] == service_id), None)
            if not service:
                await _send(session, chat_id, "الخدمة غير متاحة.")
                return True
            set_pending_service(DB_PATH, user_id, chat_id, service_id)
            await _send(
                session,
                chat_id,
                TEXT[language]["service_prompt"].format(name=service["name"] if language == "ar" else {
                    "arabic-text-cleanup": "Arabic text cleanup",
                    "text-statistics": "Text statistics",
                    "json-validation": "JSON validation",
                    "csv-profile": "CSV table profiling",
                    "email-extraction": "Email extraction",
                }.get(service_id, service["name"])),
                _service_prompt_keyboard(language),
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
    if chat_type != "private":
        await _send(session, chat_id, "لخصوصية العملاء والطلبات، استخدم المحادثة الخاصة مع البوت فقط.")
        return True

    language = get_customer_language(DB_PATH, user_id)
    if command == "/platform":
        status = PLATFORM_RUNTIME.status()
        open_tasks = list_workflow_tasks(DB_PATH, open_only=True)
        summary = (
            f"Platform status: {status['status']}\n"
            f"Implemented operations: {status['services']}\n"
            f"Categories: {', '.join(status['categories'])}\n"
            f"Open workflow tasks: {len(open_tasks)}\n"
            "Payments: manual verification only; no payment processor is connected."
            if language == "en" else
            f"حالة المنصة: {status['status']}\n"
            f"الخدمات المنفذة: {status['services']}\n"
            f"التصنيفات: {', '.join(status['categories'])}\n"
            f"المهام المفتوحة: {len(open_tasks)}\n"
            "الدفع: تحقق إداري يدوي؛ لا يوجد مزود دفع مربوط."
        )
        await _send(session, chat_id, summary, _main_keyboard(language))
        return True
    if command in {"/tools", "/platform_services"}:
        await _send_chunks(session, chat_id, _tools_text(language))
        return True
    if command == "/run":
        parts = text.split(maxsplit=2)
        if len(parts) != 3:
            await _send(session, chat_id, 'الصيغة: /run text.word_count {"text":"نصك"}')
            return True
        service_id = parts[1]
        if service_id not in PUBLIC_TOOL_IDS:
            await _send(session, chat_id, "الخدمة غير متاحة للتنفيذ المباشر.")
            return True
        try:
            payload = json.loads(parts[2])
            if not isinstance(payload, dict):
                raise ValueError("input_must_be_json_object")
            result = PLATFORM_RUNTIME.integration.execute(service_id, **payload)
            rendered = json.dumps(result, ensure_ascii=False, indent=2)
            await _send_chunks(session, chat_id, "نتيجة التنفيذ الفعلي:\n" + rendered)
        except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            await _send(session, chat_id, f"تعذر تنفيذ الأداة: {str(exc)[:250]}")
        return True
    if command in {"/language", "/lang"}:
        language = set_customer_language(DB_PATH, user_id, "en" if language == "ar" else "ar")
        await _send(session, chat_id, TEXT[language]["language_changed"], _main_keyboard(language))
        return True
    if command in {"/start", "/menu"}:
        welcome = ("Main menu\nUse Services to request work, Tools to run a platform operation, or My orders to track a request."
                   if language == "en" else "القائمة الرئيسية\nاستخدم الخدمات لطلب عمل، والأدوات لتنفيذ وظيفة مباشرة، وطلباتي لمتابعة طلب سابق.")
        await _send(session, chat_id, welcome, _main_keyboard(language))
        return True
    if command == "/help":
        help_text = (
            "Commands: /platform /tools /run SERVICE_ID JSON /services /myorders /language /talk"
            if language == "en" else
            "الأوامر: /platform لحالة المحرك، /tools للأدوات، /run SERVICE_ID JSON للتنفيذ، "
            "/services للخدمات، /myorders للطلبات، /language للغة، /talk للمساعد."
        )
        await _send(session, chat_id, help_text, _main_keyboard(language))
        return True
    if command in {"/services", "/catalog"}:
        await _show_catalog(session, chat_id, language)
        return True
    if command == "/talk":
        await _send(session, chat_id, ("Send your question or describe what you need. Use /services to create a formal request." if language == "en" else "اكتب طلبك أو سؤالك مباشرة. سأتابع معك خطوة بخطوة. استخدم /services لفتح طلب رسمي."), _main_keyboard(language))
        return True
    if command == "/resetchat":
        clear_sales_conversation(DB_PATH, user_id)
        await _send(session, chat_id, "تم مسح سجل المحادثة النصية لهذا الحساب.")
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

            await _send(
                session,
                chat_id,
                f"Quote accepted for {order['order_id']}.\n{_payment_methods_text(order['payment_reference'], language)}"
                if language == "en" else
                f"تم قبول عرض السعر للطلب {order['order_id']} بقيمة {order['quote_amount']} {order['quote_currency']}.\n"
                f"{_payment_methods_text(order['payment_reference'], language)}\n"
                "لا ترسل بيانات بطاقتك أو كلمات المرور داخل تيليغرام.",
                _main_keyboard(language),
            )
        except ValueError as exc:
            await _send(session, chat_id, f"تعذر قبول العرض: {exc}")
        return True

    if await _handle_admin_command(session, message, user_id, chat_id, admins):
        return True

    if user_id not in admins and any(
        message.get(key)
        for key in ("document", "photo", "voice", "audio", "video", "video_note", "animation")
    ):
        await _handle_customer_media(session, message, user_id, chat_id, admins, update.get("update_id"))
        return True

    service_id = get_pending_service(DB_PATH, user_id, chat_id)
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
            clear_pending_service(DB_PATH, user_id)
            await _send(
                session,
                chat_id,
                (f"Your request has been registered.\nOrder ID: {order['order_id']}\n"
                 "Status: awaiting team review.\nThe team will review the details and send a quote here.\n"
                 "No payment has been collected."
                 if language == "en" else
                 f"تم تسجيل طلبك بنجاح.\nرقم الطلب: {order['order_id']}\n"
                 "الحالة: بانتظار مراجعة الفريق.\n"
                 "الخطوة التالية: سيراجع الفريق التفاصيل ويرسل عرض السعر هنا.\n"
                 "لم يتم تحصيل أي مبلغ بعد."),
                _main_keyboard(language),
            )
            await _notify_admins(session, admins, order)
        except ValueError as exc:
            await _send(session, chat_id, f"تعذر تسجيل الطلب: {exc}")
        return True

    if text and not text.startswith("/"):
        try:
            await _customer_assistant_reply(session, user_id, chat_id, text, language)
        except (ModelConfigurationError, ModelRequestError) as exc:
            log.warning("Customer AI unavailable: %s", type(exc).__name__)
            await _send(
                session,
                chat_id,
                "المساعد الذكي غير متاح مؤقتاً. استخدم /services لتسجيل طلبك، "
                "وسيراجع الفريق التفاصيل ويرد عليك.",
            )
        except Exception as exc:
            log.error("Customer conversation failed: %s", type(exc).__name__)
            await _send(session, chat_id, "تعذر إكمال الرد حالياً. أعد إرسال رسالتك بعد قليل.")
        return True
    if command.startswith("/"):
        await _send(
            session,
            chat_id,
            "الأوامر: /services للخدمات، /talk للمحادثة، /myorders لطلباتك، "
            "/resetchat لمسح سياق المحادثة.",
        )
        return True
    return False
