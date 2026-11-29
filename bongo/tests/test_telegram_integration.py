from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

BOT_DIR = Path(__file__).resolve().parents[2] / "ops-telegram-bot"
sys.path.insert(0, str(BOT_DIR))
import sales


class FakeSession:
    pass


def _update(text: str, *, chat_type: str = "private"):
    return {
        "update_id": 5001,
        "message": {
            "message_id": 77,
            "text": text,
            "from": {"id": 1001, "first_name": "Customer"},
            "chat": {"id": 1001, "type": chat_type},
        },
    }


@pytest.fixture
def sales_harness(tmp_path, monkeypatch):
    sent = []

    async def fake_send(session, chat_id, text, markup=None):
        sent.append((chat_id, text, markup))

    monkeypatch.setattr(sales, "DB_PATH", tmp_path / "sales.sqlite3")
    monkeypatch.setattr(sales, "_send", fake_send)
    return sent


def _invoke(command: str, sent, *, chat_type: str = "private"):
    return asyncio.run(
        sales.handle_sales_update(
            FakeSession(),
            _update(command, chat_type=chat_type),
            set(),
            lambda *args, **kwargs: None,
        )
    )


def test_bot_exposes_platform_health_and_real_tool_registry(sales_harness):
    sent = sales_harness
    assert _invoke("/platform", sent) is True
    assert "الخدمات المنفذة: 10" in sent[-1][1]

    assert _invoke("/tools", sent) is True
    assert "text.word_count" in sent[-1][1]
    assert "data.csv_profile" in sent[-1][1]


def test_bot_run_command_executes_real_service(sales_harness):
    sent = sales_harness
    assert _invoke('/run text.word_count {"text":"one two three"}', sent) is True
    assert "نتيجة التنفيذ الفعلي" in sent[-1][1]
    assert '"words": 3' in sent[-1][1]


def test_bot_service_catalog_contains_only_mapped_operations(sales_harness):
    sent = sales_harness
    assert _invoke("/services", sent) is True
    message = sent[-1][1]
    assert "تنظيف النص العربي" in message
    assert "تحليل جداول CSV" in message
    assert "ممر الحلول" not in message


def test_bot_rejects_group_interactions(sales_harness):
    sent = sales_harness
    assert _invoke('/run text.word_count {"text":"one"}', sent, chat_type="group") is True
    assert "المحادثة الخاصة" in sent[-1][1]
