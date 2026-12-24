import json


def parse_provenance(value: str | None) -> dict:
    """Read an object from stored metadata, including records from older versions."""
    try:
        return validate_provenance(value or "{}")
    except (TypeError, ValueError):
        return {}


def validate_provenance(value: str) -> dict:
    def reject_nonfinite(token):
        raise ValueError(f"Invalid JSON value: {token}")

    data = json.loads(value, parse_constant=reject_nonfinite)
    if not isinstance(data, dict):
        raise ValueError("Asset provenance must be a JSON object")
    # Very large exponents can also decode to infinity.
    json.dumps(data, allow_nan=False)
    return data
