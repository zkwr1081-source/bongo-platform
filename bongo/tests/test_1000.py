from bongo import create_runtime


def test_only_explicit_implemented_services_are_registered():
    runtime = create_runtime()
    names = {service.name for service in runtime.registry.list()}
    assert len(names) == 10
    assert "ai.service_0001" not in names
    assert "system.ping" in names


def test_all_registered_services_have_real_handlers_and_capabilities():
    runtime = create_runtime()
    for service in runtime.registry.list():
        assert callable(service.handler)
        assert runtime.integration.capabilities.get(service.name)


def test_real_text_service_executes():
    runtime = create_runtime()
    result = runtime.router.dispatch("text.word_count", text="one two three")
    assert result == {
        "ok": True,
        "words": 3,
        "characters": 13,
        "non_whitespace_characters": 11,
        "lines": 1,
    }


def test_real_data_services_validate_inputs():
    runtime = create_runtime()
    valid = runtime.router.dispatch("data.json_validate", json_text='{"ready":true}')
    invalid = runtime.router.dispatch("data.json_validate", json_text="{")
    assert valid["valid"] is True
    assert valid["root_type"] == "object"
    assert invalid["valid"] is False
    assert invalid["error"] == "invalid_json"
