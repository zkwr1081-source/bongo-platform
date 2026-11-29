from bongo import create_runtime

runtime = create_runtime()
services = runtime.registry.list()

print("==========================================")
print("BONGO — PLATFORM STATUS")
print("==========================================")
print("STATUS:", runtime.status()["status"])
print("IMPLEMENTED SERVICES:", runtime.registry.count())
print("CATEGORIES:", len(runtime.registry.categories()))
print("FIRST:", services[0].name)
print("LAST:", services[-1].name)
print("TEST SERVICE:", runtime.router.dispatch("text.word_count", text="status check"))
print("==========================================")
