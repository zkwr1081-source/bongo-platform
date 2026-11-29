class ServiceRouter:
    def __init__(self, registry):
        self.registry = registry

    def dispatch(self, service_name, **kwargs):
        service = self.registry.get(service_name)
        if not service:
            raise KeyError(f"Unknown service: {service_name}")
        schema = service.input_schema or {}
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        unknown = (
            set(kwargs) - set(properties)
            if schema.get("additionalProperties") is False
            else set()
        )
        if unknown:
            raise ValueError("unknown_fields:" + ",".join(sorted(unknown)))
        missing = [name for name in required if name not in kwargs]
        if missing:
            raise ValueError("missing_required_fields:" + ",".join(missing))
        for name, value in kwargs.items():
            expected = properties.get(name, {}).get("type")
            valid = {
                "string": lambda v: isinstance(v, str),
                "boolean": lambda v: isinstance(v, bool),
                "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
                "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
                "object": lambda v: isinstance(v, dict),
                "array": lambda v: isinstance(v, list),
            }.get(expected)
            if valid and not valid(value):
                raise ValueError(f"invalid_type:{name}:{expected}")
        return service.handler(**kwargs)
