"""Utility helpers for IDs and safe JSON serialization."""

import uuid
from typing import Any

import numpy as np


def generate_prediction_id() -> str:
    """Generate a unique prediction identifier."""
    return f"pred_{uuid.uuid4().hex[:16]}"


def generate_request_id() -> str:
    """Generate a unique HTTP request correlation identifier."""
    return f"req_{uuid.uuid4().hex[:16]}"


def to_python_scalar(value: Any) -> Any:
    """Convert NumPy scalars/arrays into JSON-serializable Python types."""
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, dict):
        return {k: to_python_scalar(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_python_scalar(v) for v in value]
    return value
