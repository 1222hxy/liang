"""Strict, versioned JSON serialization for risk domain contracts."""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from decimal import Decimal, InvalidOperation
from enum import Enum
import json
import types
from typing import Any, Mapping, TypeVar, Union, get_args, get_origin, get_type_hints

from .contracts import (
    BackendRiskCapabilities,
    ProtectionPlan,
    RiskDecision,
    RiskPolicy,
    RiskReservation,
    RiskSnapshot,
    RiskState,
    RuleResult,
)


RISK_CONTRACT_SCHEMA = "liang.risk"
RISK_CONTRACT_VERSION = 1


class RiskContractError(ValueError):
    """Raised when a risk contract is not strict, known, and self-consistent."""


_TOP_LEVEL_TYPES = (
    RiskPolicy,
    RiskSnapshot,
    ProtectionPlan,
    RuleResult,
    RiskDecision,
    RiskReservation,
    RiskState,
    BackendRiskCapabilities,
)
_TYPE_HINT_CACHE: dict[type[Any], dict[str, Any]] = {}
T = TypeVar("T")


def _top_level_types() -> tuple[type[Any], ...]:
    # gate_types imports kernel, which imports this module. Resolve its intent
    # only when serialization is called, after package initialization.
    from .gate_types import RiskOrderIntent

    return (*_TOP_LEVEL_TYPES, RiskOrderIntent)


def contract_to_dict(value: object) -> dict[str, Any]:
    """Return a JSON-native version-one envelope for a public risk contract."""
    contract_type = type(value)
    if contract_type not in _top_level_types():
        raise RiskContractError(f"unsupported top-level risk contract: {contract_type.__name__}")
    return {
        "schema": RISK_CONTRACT_SCHEMA,
        "schema_version": RISK_CONTRACT_VERSION,
        "contract_type": contract_type.__name__,
        "payload": _encode(value),
    }


def contract_from_dict(
    envelope: Mapping[str, Any],
    expected_type: type[T] | None = None,
) -> T | object:
    """Decode one exact version-one envelope, rejecting drift fail-closed."""
    if not isinstance(envelope, Mapping):
        raise RiskContractError("risk contract envelope must be an object")
    expected_keys = {"schema", "schema_version", "contract_type", "payload"}
    actual_keys = set(envelope)
    if actual_keys != expected_keys:
        missing = sorted(expected_keys - actual_keys)
        extra = sorted(actual_keys - expected_keys)
        raise RiskContractError(f"risk contract envelope fields differ: missing={missing}, extra={extra}")
    if envelope["schema"] != RISK_CONTRACT_SCHEMA:
        raise RiskContractError("unsupported risk contract schema")
    if type(envelope["schema_version"]) is not int:
        raise RiskContractError("schema_version must be an integer")
    if envelope["schema_version"] != RISK_CONTRACT_VERSION:
        raise RiskContractError(
            f"unsupported risk contract version: {envelope['schema_version']}"
        )
    contract_name = envelope["contract_type"]
    type_by_name = {
        contract_type.__name__: contract_type
        for contract_type in _top_level_types()
    }
    if type(contract_name) is not str or contract_name not in type_by_name:
        raise RiskContractError(f"unsupported risk contract type: {contract_name!r}")
    contract_type = type_by_name[contract_name]
    if expected_type is not None and contract_type is not expected_type:
        raise RiskContractError(
            f"expected {expected_type.__name__}, received {contract_type.__name__}"
        )
    return _decode(envelope["payload"], contract_type, path="payload")


def dumps_contract(value: object) -> str:
    """Serialize to canonical UTF-8-compatible JSON with stable field ordering."""
    return json.dumps(
        contract_to_dict(value),
        allow_nan=False,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )


def loads_contract(text: str, expected_type: type[T] | None = None) -> T | object:
    """Parse strict JSON and decode a versioned risk contract."""
    if type(text) is not str:
        raise RiskContractError("serialized risk contract must be text")
    try:
        envelope = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite_constant,
        )
    except (json.JSONDecodeError, RiskContractError) as exc:
        if isinstance(exc, RiskContractError):
            raise
        raise RiskContractError(f"invalid risk contract JSON: {exc}") from exc
    return contract_from_dict(envelope, expected_type)


def _encode(value: object) -> Any:
    if value is None or type(value) in {str, int, bool}:
        return value
    if isinstance(value, Decimal):
        return _decimal_to_string(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, tuple):
        return [_encode(item) for item in value]
    if is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: _encode(getattr(value, field.name))
            for field in fields(value)
        }
    raise RiskContractError(f"unsupported risk contract value: {type(value).__name__}")


def _decode(value: Any, annotation: Any, *, path: str) -> Any:
    origin = get_origin(annotation)
    if origin in (Union, types.UnionType):
        union_args = get_args(annotation)
        if value is None and type(None) in union_args:
            return None
        candidates = tuple(arg for arg in union_args if arg is not type(None))
        errors: list[str] = []
        for candidate in candidates:
            try:
                return _decode(value, candidate, path=path)
            except RiskContractError as exc:
                errors.append(str(exc))
        raise RiskContractError(f"{path} does not match its union type: {errors}")
    if origin is tuple:
        if not isinstance(value, list):
            raise RiskContractError(f"{path} must be an array")
        item_types = get_args(annotation)
        if len(item_types) != 2 or item_types[1] is not Ellipsis:
            raise RiskContractError(f"{path} uses an unsupported tuple annotation")
        return tuple(
            _decode(item, item_types[0], path=f"{path}[{index}]")
            for index, item in enumerate(value)
        )
    if annotation is Decimal:
        if type(value) is not str:
            raise RiskContractError(f"{path} Decimal must be encoded as a string")
        try:
            parsed = Decimal(value)
        except InvalidOperation as exc:
            raise RiskContractError(f"{path} is not a Decimal") from exc
        if not parsed.is_finite() or _decimal_to_string(parsed) != value:
            raise RiskContractError(f"{path} is not a canonical finite Decimal string")
        return parsed
    if isinstance(annotation, type) and issubclass(annotation, Enum):
        if type(value) is not str:
            raise RiskContractError(f"{path} enum must be encoded as a string")
        try:
            return annotation(value)
        except ValueError as exc:
            raise RiskContractError(f"{path} contains unknown {annotation.__name__} value") from exc
    if isinstance(annotation, type) and is_dataclass(annotation):
        if not isinstance(value, Mapping):
            raise RiskContractError(f"{path} must be an object")
        field_by_name = {field.name: field for field in fields(annotation)}
        expected_keys = set(field_by_name)
        actual_keys = set(value)
        if actual_keys != expected_keys:
            missing = sorted(expected_keys - actual_keys)
            extra = sorted(actual_keys - expected_keys)
            raise RiskContractError(f"{path} fields differ: missing={missing}, extra={extra}")
        type_hints = _TYPE_HINT_CACHE.setdefault(annotation, get_type_hints(annotation))
        kwargs = {
            name: _decode(value[name], type_hints[name], path=f"{path}.{name}")
            for name in field_by_name
        }
        try:
            return annotation(**kwargs)
        except ValueError as exc:
            raise RiskContractError(f"{path} violates {annotation.__name__}: {exc}") from exc
    if annotation is str:
        if type(value) is not str:
            raise RiskContractError(f"{path} must be a string")
        return value
    if annotation is int:
        if type(value) is not int:
            raise RiskContractError(f"{path} must be an integer")
        return value
    if annotation is bool:
        if type(value) is not bool:
            raise RiskContractError(f"{path} must be a boolean")
        return value
    if annotation is type(None):
        if value is not None:
            raise RiskContractError(f"{path} must be null")
        return None
    raise RiskContractError(f"{path} uses unsupported annotation {annotation!r}")


def _decimal_to_string(value: Decimal) -> str:
    if not value.is_finite():
        raise RiskContractError("risk contract Decimal values must be finite")
    if value == 0:
        return "0"
    rendered = format(value, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise RiskContractError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def _reject_non_finite_constant(value: str) -> None:
    raise RiskContractError(f"non-finite JSON number is forbidden: {value}")


__all__ = [
    "RISK_CONTRACT_SCHEMA",
    "RISK_CONTRACT_VERSION",
    "RiskContractError",
    "contract_from_dict",
    "contract_to_dict",
    "dumps_contract",
    "loads_contract",
]
