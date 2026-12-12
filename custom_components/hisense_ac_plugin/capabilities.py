"""Interpret ConnectLife property declarations before exposing controls."""
from __future__ import annotations

from math import isfinite


def properties_for(api, device, key):
    """Read the original access flags, which filtered parsers may omit."""
    model = (str(device.type_code), str(device.feature_code))
    return [
        prop for prop in getattr(api, "_property_lists", {}).get(model, ())
        if isinstance(prop, dict) and prop.get("propertyKey") == key
    ]


def permits_write(parser, key, properties):
    """A read-only or contradictory declaration overrides status evidence."""
    attr = getattr(parser, "attributes", {}).get(key)
    flags = [getattr(attr, "read_write", None)]
    flags.extend(
        prop.get(field)
        for prop in properties
        for field in ("readWrite", "readWriteType", "rw")
    )
    # Compare write permission, not spelling. Unknown flags cannot grant access.
    for flag in flags:
        if flag is None or not str(flag).strip():
            continue
        normalized = "".join(c for c in str(flag).upper() if c.isalnum())
        if normalized not in {"W", "RW", "WR", "WRITE", "READWRITE", "WRITEREAD"}:
            return False
    return True


def temperature_value(raw):
    """Reject missing and non-finite readings without discarding zero."""
    if isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (ValueError, TypeError, OverflowError):
        return None
    return value if isfinite(value) else None
