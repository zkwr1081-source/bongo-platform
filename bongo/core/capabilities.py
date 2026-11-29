from dataclasses import dataclass, field
from typing import Any


@dataclass
class Capability:
    name: str
    description: str
    tags: list[str] = field(default_factory=list)
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)


class CapabilityIndex:
    def __init__(self):
        self._index: dict[str, list[Capability]] = {}

    def add(self, service_name, capability):
        self._index.setdefault(service_name, []).append(capability)

    def get(self, service_name):
        return list(self._index.get(service_name, []))

    def search(self, query):
        normalized = str(query).strip().casefold()
        if not normalized:
            return []
        results = []
        for service, capabilities in self._index.items():
            for capability in capabilities:
                text = " ".join(
                    [capability.name, capability.description, " ".join(capability.tags)]
                ).casefold()
                if normalized in text:
                    results.append({
                        "service": service,
                        "capability": capability.name,
                        "description": capability.description,
                        "tags": capability.tags,
                    })
        return results
