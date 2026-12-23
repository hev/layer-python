import base64
import struct
from array import array
from collections.abc import Callable, Sequence
from typing import Any, Literal

from pydantic import BaseModel


def encode_vector(values: Sequence[float]) -> str:
    """Encode numeric values as standard base64 of little-endian float32."""
    return base64.b64encode(struct.pack(f"<{len(values)}f", *values)).decode("ascii")


def decode_vector(data: str, dtype: Literal["f32", "f16", "i8"] = "f32") -> list[float]:
    """Decode little-endian vector bytes, returning floats for all formats."""
    fmt = {"f32": "<f", "f16": "<e", "i8": "<b"}.get(dtype)
    if fmt is None:
        raise ValueError(f"unsupported vector dtype: {dtype}")
    raw = base64.b64decode(data, validate=True)
    if len(raw) % struct.calcsize(fmt):
        raise ValueError("invalid vector byte length")
    return [float(value) for value, in struct.iter_unpack(fmt, raw)]


def _encode_dense(value: Any) -> Any:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return value
    if not len(value):
        return [] if isinstance(value, (array, memoryview)) else value
    if all(type(x) in (int, float) for x in value):
        return encode_vector(value)
    return value


def _map_changed(values: Any, transform: Callable[[Any], Any]) -> Any:
    if not isinstance(values, (list, tuple)):
        return values
    result = values
    for index, value in enumerate(values):
        updated = transform(value)
        if updated is not value:
            if result is values:
                result = list(values)
            result[index] = updated
    return result


def prepare_write(body: Any) -> Any:
    # Encode before Pydantic's JSON conversion, which cannot serialize array('f').
    fields = body.model_extra if isinstance(body, BaseModel) else body
    if not isinstance(fields, dict):
        return body
    names = {"vector"}
    schema = fields.get("schema")
    for name, field in schema.items() if isinstance(schema, dict) else ():
        ann = field.get("ann") if isinstance(field, dict) else None
        kind = field.get("type") if isinstance(field, dict) else field
        if isinstance(kind, str) and kind.endswith("[]"):
            names.discard(name)
        elif ann is True or isinstance(ann, dict):
            names.add(name)

    def encode_fields(row: Any, columns: bool = False) -> Any:
        if not isinstance(row, dict):
            return row
        result = row
        for name in names.intersection(row):
            value = row[name]
            updated = _map_changed(value, _encode_dense) if columns else _encode_dense(value)
            if updated is not value:
                if result is row:
                    result = row.copy()
                result[name] = updated
        return result

    changes = {}
    rows = fields.get("upsert_rows")
    columns = fields.get("upsert_columns")
    if (updated := _map_changed(rows, encode_fields)) is not rows:
        changes["upsert_rows"] = updated
    if (updated := encode_fields(columns, True)) is not columns:
        changes["upsert_columns"] = updated
    if not changes:
        return body
    if isinstance(body, BaseModel):
        return body.model_copy(update=changes)
    return {**body, **changes}
