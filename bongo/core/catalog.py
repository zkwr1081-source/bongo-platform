"""The service catalog is the explicit built-in registry, not generated entries."""
from bongo.services.builtin import BUILTIN_SERVICES

SERVICE_CATALOG = tuple(BUILTIN_SERVICES)


def list_service_definitions():
    return list(SERVICE_CATALOG)
