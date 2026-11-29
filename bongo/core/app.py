from bongo.core.runtime import BongoRuntime
from bongo.services.builtin import BUILTIN_SERVICES
from bongo.core.integration import IntegrationLayer


def create_runtime() -> BongoRuntime:
    """Build the platform from implemented services only."""
    runtime = BongoRuntime()
    for service in BUILTIN_SERVICES:
        runtime.register(service)
    runtime.integration = IntegrationLayer(runtime)
    for service in runtime.registry.list():
        runtime.integration.register_service_capability(
            service.name,
            name=f"{service.name}.execute",
            description=service.description,
            tags=[service.category, "bongo", "implemented"],
            input_schema=service.input_schema,
            output_schema=service.output_schema,
        )
    return runtime
