"""Explicit decoding constraints for individual live requests.

Only a caller that owns a wire contract can opt a request into constrained
decoding. The caller still parses the returned text and checks its evidence.
"""
import os

from pydantic import BaseModel


def live_format(value=None):
    if value is None:
        value = os.getenv("YINING_LIVE_FORMAT", "json_object")
    if value not in ("json_object", "json_schema"):
        raise ValueError("Unknown live response format")
    return value


def _close(node):
    """Use closed objects in definitions, array items and nullable branches."""
    node.pop("default", None)
    node.pop("title", None)
    fields = node.get("properties", {})
    if node.get("type") == "object":
        if node.get("additionalProperties", False) is not False or "properties" not in node:
            raise ValueError("Live JSON schema requires fixed object keys")
        node["additionalProperties"] = False
        node["required"] = list(fields)
    for child in fields.values():
        _close(child)
    for child in node.get("$defs", {}).values():
        _close(child)
    if "items" in node:
        _close(node["items"])
    for key in ("anyOf", "prefixItems"):
        for child in node.get(key, ()):
            _close(child)


def response_format(model, schema: type[BaseModel] | None):
    if schema is None or live_format(getattr(model, "live_format", None)) == "json_object":
        return {"type": "json_object"}
    spec = schema.model_json_schema()
    if spec.get("type") != "object":
        raise ValueError("Live JSON schema requires an object root")
    _close(spec)
    return {"type": "json_schema", "json_schema": {
        "name": schema.__name__, "strict": True, "schema": spec}}
