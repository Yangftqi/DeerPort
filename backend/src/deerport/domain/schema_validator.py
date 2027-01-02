"""Dynamic property validation against NodeTypeSchema.fields_schema_json."""

from __future__ import annotations

import datetime as dt
from typing import Any
from urllib.parse import urlsplit

from deerport.domain.errors import ValidationError

SUPPORTED_FIELD_TYPES = {
    "text",
    "number",
    "boolean",
    "date",
    "enum",
    "rating",
    "multi_rating",
    "external_id",
    "string_list",
    "json",
}


def validate_fields_schema_definition(fields_schema: dict[str, Any]) -> dict[str, Any]:
    """Validate a NodeTypeSchema fields definition dictionary."""
    if not isinstance(fields_schema, dict):
        raise ValidationError("fields_schema must be a JSON object")

    normalized: dict[str, Any] = {}
    for field_name, spec in fields_schema.items():
        if not isinstance(field_name, str) or not field_name.strip():
            raise ValidationError("Field name must be a non-empty string")
        if not isinstance(spec, dict):
            raise ValidationError(f"Field '{field_name}' spec must be an object")
        field_type = spec.get("type")
        if field_type not in SUPPORTED_FIELD_TYPES:
            raise ValidationError(
                f"Field '{field_name}' has unsupported type '{field_type}'",
                details={"supported_types": sorted(SUPPORTED_FIELD_TYPES)},
            )
        if field_type == "enum":
            options = spec.get("options")
            if not isinstance(options, list) or not options or not all(
                isinstance(opt, str) for opt in options
            ):
                raise ValidationError(
                    f"Enum field '{field_name}' requires non-empty string 'options'"
                )
        normalized[field_name] = dict(spec)
    return normalized


def validate_properties_against_schema(
    properties: dict[str, Any],
    fields_schema: dict[str, Any],
    *,
    allow_unknown: bool = False,
) -> dict[str, Any]:
    """Validate node properties_json against its NodeTypeSchema."""
    if not isinstance(properties, dict):
        raise ValidationError("properties must be a JSON object")

    errors: list[dict[str, Any]] = []
    cleaned: dict[str, Any] = {}

    for key, spec in fields_schema.items():
        if key not in properties or properties[key] is None:
            if spec.get("required"):
                errors.append({"field": key, "message": "Field is required"})
            continue
        value = properties[key]
        try:
            cleaned[key] = _validate_single_value(key, value, spec)
        except ValidationError as exc:
            errors.append({"field": key, "message": exc.message})

    for key, value in properties.items():
        if key in fields_schema:
            continue
        if not allow_unknown:
            errors.append({"field": key, "message": "Unknown property not defined in schema"})
        else:
            cleaned[key] = value

    if errors:
        raise ValidationError(
            "Node properties failed schema validation",
            code="SCHEMA_VALIDATION_FAILED",
            details={"errors": errors},
        )
    return cleaned


def _validate_single_value(key: str, value: Any, spec: dict[str, Any]) -> Any:
    ftype = spec["type"]

    if ftype == "text":
        if not isinstance(value, str):
            raise ValidationError(f"Expected string for '{key}'")
        max_len = spec.get("max_length")
        if max_len is not None and len(value) > int(max_len):
            raise ValidationError(f"String length exceeds {max_len}")
        return value

    if ftype == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValidationError(f"Expected number for '{key}'")
        min_v = spec.get("min")
        max_v = spec.get("max")
        if min_v is not None and value < min_v:
            raise ValidationError(f"Value must be >= {min_v}")
        if max_v is not None and value > max_v:
            raise ValidationError(f"Value must be <= {max_v}")
        return value

    if ftype == "boolean":
        if not isinstance(value, bool):
            raise ValidationError(f"Expected boolean for '{key}'")
        return value

    if ftype == "date":
        if not isinstance(value, str):
            raise ValidationError(f"Expected ISO date string (YYYY-MM-DD) for '{key}'")
        try:
            dt.date.fromisoformat(value[:10])
        except ValueError as exc:
            raise ValidationError(f"Invalid ISO date format for '{key}'") from exc
        return value

    if ftype == "enum":
        if not isinstance(value, str) or value not in spec["options"]:
            raise ValidationError(
                f"Value must be one of {spec['options']}"
            )
        return value

    if ftype == "rating":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValidationError(f"Expected numeric rating for '{key}'")
        min_r = spec.get("min", 1)
        max_r = spec.get("max", 10)
        if value < min_r or value > max_r:
            raise ValidationError(f"Rating must be between {min_r} and {max_r}")
        return round(float(value), 2)

    if ftype == "multi_rating":
        if not isinstance(value, dict):
            raise ValidationError(f"Expected object mapping dimension -> rating for '{key}'")
        min_r = spec.get("min", 1)
        max_r = spec.get("max", 10)
        out: dict[str, float] = {}
        for dim, score in value.items():
            if not isinstance(dim, str) or not dim.strip():
                raise ValidationError("Dimension name must be non-empty string")
            if isinstance(score, bool) or not isinstance(score, (int, float)):
                raise ValidationError(f"Rating for '{dim}' must be numeric")
            if score < min_r or score > max_r:
                raise ValidationError(
                    f"Rating for '{dim}' must be between {min_r} and {max_r}"
                )
            out[dim.strip()] = round(float(score), 2)
        return out

    if ftype == "external_id":
        if not isinstance(value, dict):
            raise ValidationError(f"Expected object {{platform, id}} for '{key}'")
        platform = value.get("platform")
        ext_id = value.get("id")
        if not isinstance(platform, str) or not platform.strip():
            raise ValidationError("external_id.platform must be a non-empty string")
        if not isinstance(ext_id, (str, int)) or not str(ext_id).strip():
            raise ValidationError("external_id.id must be non-empty")
        result = {"platform": platform.strip(), "id": str(ext_id).strip()}
        if "url" in value and value["url"] is not None:
            if not isinstance(value["url"], str):
                raise ValidationError("external_id.url must be a string")
            cleaned_url = value["url"].strip()
            if cleaned_url:
                try:
                    parsed = urlsplit(cleaned_url)
                    hostname = parsed.hostname
                except ValueError as exc:
                    raise ValidationError(
                        "external_id.url is not a valid absolute http:// or https:// URL"
                    ) from exc
                if parsed.scheme.lower() not in ("http", "https") or not hostname:
                    raise ValidationError(
                        "external_id.url must be an absolute http:// or https:// URL"
                    )
                result["url"] = cleaned_url
        return result

    if ftype == "string_list":
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValidationError(f"Expected list of strings for '{key}'")
        return [v.strip() for v in value if v.strip()]

    if ftype == "json":
        return value

    raise ValidationError(f"Unsupported field type '{ftype}'")


def flatten_properties_to_text(properties: dict[str, Any]) -> str:
    """Extract searchable plain text tokens from properties_json for FTS5."""
    parts: list[str] = []

    def _walk(val: Any) -> None:
        if val is None or isinstance(val, bool):
            return
        if isinstance(val, (str, int, float)):
            parts.append(str(val))
        elif isinstance(val, list):
            for item in val:
                _walk(item)
        elif isinstance(val, dict):
            for k, v in val.items():
                parts.append(str(k))
                _walk(v)

    _walk(properties)
    return " ".join(parts)
