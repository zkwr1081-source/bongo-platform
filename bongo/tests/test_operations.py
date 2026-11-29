from __future__ import annotations

import hashlib

import pytest

from bongo import create_runtime
from bongo.services.operations import normalize_arabic, profile_csv, validate_json


def test_arabic_normalization_removes_tashkeel_and_tatweel():
    result = normalize_arabic("إِختبــار")
    assert result["ok"] is True
    assert result["text"] == "اختبار"
    assert result["changed"] is True


def test_word_count_handles_empty_and_multiline_text():
    runtime = create_runtime()
    assert runtime.integration.execute("text.word_count", text="")["words"] == 0
    result = runtime.integration.execute("text.word_count", text="one two\nثلاثة")
    assert result["words"] == 3
    assert result["lines"] == 2


def test_json_validation_reports_invalid_position_and_valid_shape():
    assert validate_json('{"ok":true}')["valid"] is True
    invalid = validate_json('{"ok":}')
    assert invalid["valid"] is False
    assert invalid["line"] == 1
    assert invalid["column"] > 0


def test_csv_profile_counts_rows_columns_and_empty_cells():
    result = profile_csv("name,age\nAli,20\nSara,\n")
    assert result["valid"] is True
    assert result["rows"] == 2
    assert result["columns"] == 2
    assert result["empty_cells_by_column"]["age"] == 1


def test_csv_profile_rejects_duplicate_headers_and_malformed_rows():
    assert profile_csv("a,a\n1,2")["error"] == "duplicate_headers"
    malformed = profile_csv("a,b\n1,2,3")
    assert malformed["valid"] is False
    assert malformed["malformed_row_numbers"] == [2]


def test_csv_profile_enforces_row_and_delimiter_limits():
    with pytest.raises(ValueError, match="csv_row_limit_exceeded"):
        profile_csv("a\n" + "x\n" * 10_001)
    with pytest.raises(ValueError, match="invalid_csv_delimiter"):
        profile_csv("a;b", delimiter="\n")


def test_service_router_enforces_schema_and_handler_limits():
    runtime = create_runtime()
    with pytest.raises(ValueError, match="missing_required_fields"):
        runtime.integration.execute("text.word_count")
    with pytest.raises(ValueError, match="unknown_fields"):
        runtime.integration.execute("text.word_count", text="x", extra="y")
    with pytest.raises(ValueError, match="text_too_large"):
        runtime.integration.execute("text.word_count", text="x" * 50_001)


def test_sha256_is_a_real_deterministic_digest():
    result = create_runtime().integration.execute("security.sha256_text", text="abc")
    assert result["digest"] == hashlib.sha256(b"abc").hexdigest()


def test_public_catalog_contains_only_real_engine_mappings():
    from bongo.monetization.services import list_services

    runtime = create_runtime()
    for item in list_services():
        engine = runtime.registry.get(item["engine_service"])
        assert engine is not None
        assert callable(engine.handler)
