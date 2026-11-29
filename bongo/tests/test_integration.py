from bongo import create_runtime


def test_integration_exists():
    runtime = create_runtime()
    assert runtime.integration is not None


def test_every_service_has_capability():
    runtime = create_runtime()
    for service in runtime.registry.list():
        assert runtime.integration.capabilities.get(service.name)


def test_discovery_finds_implemented_csv_service():
    runtime = create_runtime()
    results = runtime.integration.find("csv")
    assert any(item["service"] == "data.csv_profile" for item in results)


def test_integrated_execution_runs_real_handler():
    runtime = create_runtime()
    result = runtime.integration.execute(
        "text.normalize_arabic",
        text="إِختبارـ",
    )
    assert result["ok"] is True
    assert result["text"] == "اختبار"
