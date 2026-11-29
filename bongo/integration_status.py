import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bongo import create_runtime

runtime = create_runtime()
services = runtime.registry.list()
capabilities = sum(
    len(runtime.integration.capabilities.get(service.name))
    for service in services
)

print("==========================================")
print("BONGO — PLATFORM STATUS")
print("==========================================")
print("STATUS:", runtime.status()["status"])
print("IMPLEMENTED SERVICES:", len(services))
print("CAPABILITIES:", capabilities)
print("CATEGORIES:", ", ".join(runtime.registry.categories()))
results = runtime.integration.find("csv")
print("CSV DISCOVERY RESULTS:", len(results))
result = runtime.integration.execute("text.word_count", text="platform status")
print("REAL EXECUTION:", result)
print("==========================================")
