from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class Service:
    name: str
    category: str
    handler: Callable[..., Any]
    description: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)


class ServiceRegistry:
    def __init__(self):
        self._services: dict[str, Service] = {}

    def register(self, service: Service):
        if not service.name or "." not in service.name:
            raise ValueError("service_name_must_be_namespaced")
        if not callable(service.handler):
            raise ValueError("service_handler_must_be_callable")
        if service.name in self._services:
            raise ValueError(f"Service already registered: {service.name}")
        self._services[service.name] = service
        return service

    def get(self, name: str):
        return self._services.get(name)

    def list(self):
        return list(self._services.values())

    def count(self):
        return len(self._services)

    def categories(self):
        return sorted({service.category for service in self._services.values()})
