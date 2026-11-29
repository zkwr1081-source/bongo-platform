"""Customer-facing service catalogue. Prices are quoted after scope review."""

from __future__ import annotations

SERVICES: tuple[dict[str, str], ...] = (
    {
        "service_id": "arabic-transcription",
        "name": "تفريغ الصوت العربي",
        "description": "تحويل التسجيلات العربية إلى نص منسق ومراجع.",
        "delivery": "ملف DOCX أو TXT بحسب الاتفاق.",
    },
    {
        "service_id": "documents",
        "name": "تنسيق وتحويل المستندات",
        "description": "تحويل PDF وWord، تنسيق الصفحات والجداول وتجهيز الملفات.",
        "delivery": "ملف نهائي قابل للتنزيل.",
    },
    {
        "service_id": "spreadsheets",
        "name": "Excel وCSV والتقارير",
        "description": "تنظيف البيانات، تنظيم الجداول، إعداد تقارير ولوحات متابعة.",
        "delivery": "ملف Excel أو CSV أو تقرير PDF.",
    },
    {
        "service_id": "telegram-automation",
        "name": "بوتات تيليغرام والأتمتة",
        "description": "بناء بوت استقبال طلبات، قوائم خدمات، تنبيهات وسير عمل.",
        "delivery": "بوت مضبوط مع تعليمات التشغيل والتسليم.",
    },
    {
        "service_id": "business-dashboard",
        "name": "لوحات إدارة ومتابعة الأعمال",
        "description": "لوحات متابعة العملاء والطلبات والمبيعات والمؤشرات.",
        "delivery": "لوحة ويب أو تقرير بحسب نطاق العمل.",
    },
)

SERVICE_BY_ID = {item["service_id"]: item for item in SERVICES}


def list_services() -> list[dict[str, str]]:
    return [dict(item) for item in SERVICES]


def get_service(service_id: str) -> dict[str, str] | None:
    item = SERVICE_BY_ID.get(service_id)
    return dict(item) if item else None
