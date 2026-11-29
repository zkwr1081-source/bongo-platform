"""Explicit built-in service registry. Every listed service has a real handler."""
from __future__ import annotations

from bongo.core.registry import Service
from bongo.services import operations

_TEXT = {"type": "string", "maxLength": 50000}
_OBJECT = {"type": "object", "properties": {}, "additionalProperties": False}

BUILTIN_SERVICES = [
    Service(
        "system.ping", "system", operations.ping, "فحص اتصال محرك الخدمات",
        input_schema=_OBJECT,
    ),
    Service(
        "system.info", "system", operations.system_info, "معلومات تشغيل آمنة عن المنصة",
        input_schema=_OBJECT,
    ),
    Service(
        "utility.echo", "utility", operations.echo, "إرجاع النص المدخل للتحقق من المسار",
        input_schema={"type": "object", "properties": {"text": _TEXT}, "required": ["text"], "additionalProperties": False},
    ),
    Service(
        "text.normalize_arabic", "text", operations.normalize_arabic,
        "تنظيف النص العربي وإزالة التشكيل والتطويل وتوحيد الألف",
        input_schema={"type": "object", "properties": {"text": _TEXT, "remove_diacritics": {"type": "boolean"}}, "required": ["text"], "additionalProperties": False},
    ),
    Service(
        "text.word_count", "text", operations.word_count, "إحصاء الكلمات والمحارف والأسطر",
        input_schema={"type": "object", "properties": {"text": _TEXT}, "required": ["text"], "additionalProperties": False},
    ),
    Service(
        "data.json_validate", "data", operations.validate_json, "التحقق من بنية JSON وصحته",
        input_schema={"type": "object", "properties": {"json_text": _TEXT}, "required": ["json_text"], "additionalProperties": False},
    ),
    Service(
        "data.csv_profile", "data", operations.profile_csv,
        "تحليل بنية CSV وعدد الصفوف والأعمدة والخلايا الفارغة",
        input_schema={"type": "object", "properties": {"csv_text": {"type": "string", "maxLength": 1000000}, "delimiter": {"type": "string", "maxLength": 1}}, "required": ["csv_text"], "additionalProperties": False},
    ),
    Service(
        "text.extract_emails", "text", operations.extract_emails, "استخراج عناوين البريد الإلكتروني من نص",
        input_schema={"type": "object", "properties": {"text": _TEXT}, "required": ["text"], "additionalProperties": False},
    ),
    Service(
        "security.sha256_text", "security", operations.sha256_text, "حساب بصمة SHA-256 لنص",
        input_schema={"type": "object", "properties": {"text": _TEXT}, "required": ["text"], "additionalProperties": False},
    ),
    Service(
        "text.slugify", "text", operations.slugify, "إنشاء معرّف نصي URL-safe",
        input_schema={"type": "object", "properties": {"text": {"type": "string", "maxLength": 2000}}, "required": ["text"], "additionalProperties": False},
    ),
]
