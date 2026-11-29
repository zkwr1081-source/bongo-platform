"""Bounded, deterministic service implementations used by the platform and bot."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import unicodedata
from typing import Any

MAX_TEXT_CHARS = 50_000
MAX_CSV_CHARS = 1_000_000
MAX_CSV_ROWS = 10_000
MAX_CSV_COLUMNS = 200
_EMAIL_RE = re.compile(r"(?<![\w.+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w.-])", re.I)
_ARABIC_DIACRITICS = dict.fromkeys(range(0x064B, 0x0660), None)
_ARABIC_DIACRITICS[0x0670] = None


def _text(value: Any, field: str = "text", limit: int = MAX_TEXT_CHARS) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field}_must_be_text")
    if len(value) > limit:
        raise ValueError(f"{field}_too_large")
    return value


def ping(**kwargs: Any) -> dict[str, Any]:
    return {"ok": True, "service": "system.ping", "status": "online"}


def echo(text: str = "", **kwargs: Any) -> dict[str, Any]:
    return {"ok": True, "text": _text(text)}


def system_info(**kwargs: Any) -> dict[str, Any]:
    return {
        "ok": True,
        "platform": "BONGO",
        "service_registry": "explicit",
        "generated_services": False,
    }


def normalize_arabic(text: str, remove_diacritics: bool = True) -> dict[str, Any]:
    value = _text(text)
    value = value.replace("\u0640", "")
    if remove_diacritics:
        value = value.translate(_ARABIC_DIACRITICS)
    value = value.translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي"}))
    return {"ok": True, "text": value, "changed": value != text}


def word_count(text: str) -> dict[str, Any]:
    value = _text(text)
    words = value.split()
    return {
        "ok": True,
        "words": len(words),
        "characters": len(value),
        "non_whitespace_characters": sum(not char.isspace() for char in value),
        "lines": len(value.splitlines()) if value else 0,
    }


def validate_json(json_text: str) -> dict[str, Any]:
    value = _text(json_text, "json_text", MAX_TEXT_CHARS)
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        return {
            "ok": True,
            "valid": False,
            "error": "invalid_json",
            "line": exc.lineno,
            "column": exc.colno,
        }
    root_type = (
        "null" if parsed is None else
        "boolean" if isinstance(parsed, bool) else
        "object" if isinstance(parsed, dict) else
        "array" if isinstance(parsed, list) else
        "number" if isinstance(parsed, (int, float)) else
        "string"
    )
    result: dict[str, Any] = {"ok": True, "valid": True, "root_type": root_type}
    if isinstance(parsed, dict):
        result["top_level_keys"] = list(parsed.keys())[:100]
    elif isinstance(parsed, list):
        result["array_length"] = len(parsed)
    return result


def profile_csv(csv_text: str, delimiter: str = ",") -> dict[str, Any]:
    value = _text(csv_text, "csv_text", MAX_CSV_CHARS)
    if not isinstance(delimiter, str) or len(delimiter) != 1 or delimiter in '\r\n"':
        raise ValueError("invalid_csv_delimiter")
    reader = csv.reader(io.StringIO(value, newline=""), delimiter=delimiter, strict=True)
    try:
        headers = [item.strip() for item in next(reader)]
    except StopIteration:
        return {"ok": True, "valid": False, "error": "empty_csv"}
    except csv.Error:
        return {"ok": True, "valid": False, "error": "malformed_csv"}
    if not headers or len(headers) > MAX_CSV_COLUMNS or any(not item for item in headers):
        return {"ok": True, "valid": False, "error": "invalid_header"}
    if len(set(headers)) != len(headers):
        return {"ok": True, "valid": False, "error": "duplicate_headers"}

    malformed: list[int] = []
    empty_counts = [0] * len(headers)
    row_count = 0
    try:
        for row in reader:
            row_count += 1
            if row_count > MAX_CSV_ROWS:
                raise ValueError("csv_row_limit_exceeded")
            if len(row) != len(headers):
                malformed.append(row_count + 1)
            for index in range(len(headers)):
                if index >= len(row) or not row[index].strip():
                    empty_counts[index] += 1
    except csv.Error:
        return {"ok": True, "valid": False, "error": "malformed_csv"}

    return {
        "ok": True,
        "valid": not malformed,
        "columns": len(headers),
        "rows": row_count,
        "headers": headers,
        "malformed_row_numbers": malformed[:100],
        "empty_cells_by_column": dict(zip(headers, empty_counts)),
    }


def extract_emails(text: str) -> dict[str, Any]:
    value = _text(text)
    found = list(dict.fromkeys(match.group(0) for match in _EMAIL_RE.finditer(value)))
    return {"ok": True, "count": len(found), "emails": found[:200]}


def sha256_text(text: str) -> dict[str, Any]:
    value = _text(text)
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
    return {"ok": True, "algorithm": "SHA-256", "digest": digest, "characters": len(value)}


def slugify(text: str) -> dict[str, Any]:
    value = _text(text, limit=2_000).strip().lower()
    value = unicodedata.normalize("NFKD", value)
    value = "".join(char for char in value if not unicodedata.combining(char))
    value = re.sub(r"[^\w]+", "-", value, flags=re.UNICODE).strip("-_")
    return {"ok": True, "slug": value[:160]}
