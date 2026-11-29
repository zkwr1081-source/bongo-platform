"""Customer-facing catalog. Each offer maps to an implemented platform operation."""
from __future__ import annotations

SERVICES: tuple[dict[str, str], ...] = (
    {
        "service_id": "arabic-text-cleanup",
        "name": "تنظيف النص العربي",
        "description": "إزالة التشكيل والتطويل وتوحيد صيغ الألف والياء.",
        "delivery": "نص منسق وجاهز للنسخ.",
        "engine_service": "text.normalize_arabic",
    },
    {
        "service_id": "text-statistics",
        "name": "إحصاء النص والكلمات",
        "description": "حساب الكلمات والمحارف والأسطر بدقة.",
        "delivery": "تقرير إحصائي مختصر.",
        "engine_service": "text.word_count",
    },
    {
        "service_id": "json-validation",
        "name": "فحص ملفات JSON",
        "description": "التحقق من صحة JSON ونوع البنية ومفاتيح المستوى الأعلى.",
        "delivery": "نتيجة تحقق مع موضع الخطأ عند وجوده.",
        "engine_service": "data.json_validate",
    },
    {
        "service_id": "csv-profile",
        "name": "تحليل جداول CSV",
        "description": "إحصاء الصفوف والأعمدة واكتشاف الصفوف غير المتوافقة والخلايا الفارغة.",
        "delivery": "تقرير بنية الجدول وجودة البيانات.",
        "engine_service": "data.csv_profile",
    },
    {
        "service_id": "email-extraction",
        "name": "استخراج عناوين البريد",
        "description": "استخراج عناوين البريد الإلكتروني المميزة من نص.",
        "delivery": "قائمة عناوين فريدة.",
        "engine_service": "text.extract_emails",
    },
)

SERVICE_BY_ID = {item["service_id"]: item for item in SERVICES}


def list_services() -> list[dict[str, str]]:
    return [dict(item) for item in SERVICES]


def get_service(service_id: str) -> dict[str, str] | None:
    item = SERVICE_BY_ID.get(service_id)
    return dict(item) if item else None
