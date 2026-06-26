"""Compatibility helpers for working with both Pydantic v1 and v2 APIs.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


def model_validate(schema_model: type[BaseModel], payload: Any) -> BaseModel:
    """Validate payload against the given schema model, supporting both Pydantic v1 and v2.
    """
    if hasattr(schema_model, "model_validate"):
        return schema_model.model_validate(payload)  # type: ignore[attr-defined]
    return schema_model.parse_obj(payload)  # type: ignore[attr-defined]


def model_to_dict(instance: BaseModel) -> dict[str, Any]:
    """Convert a Pydantic model instance to a plain dictionary regardless of version.
    """
    if hasattr(instance, "model_dump"):
        return instance.model_dump()  # type: ignore[attr-defined]
    return instance.dict()


__all__ = ["model_validate", "model_to_dict"]

