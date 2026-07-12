"""Strict parser for ``strategy.toml`` schema v1."""

from __future__ import annotations

import math
import re
import tomllib
from collections.abc import Mapping
from typing import Any, NoReturn

from .contracts import (
    MarketContract,
    ParameterSpec,
    RiskDeclaration,
    StrategyManifest,
    TimeframeContract,
    UniverseContract,
)
from .diagnostics import BundleValidationError, error


STRATEGY_BUNDLE_SCHEMA = "liang.strategy-bundle"
STRATEGY_BUNDLE_SCHEMA_VERSION = 1
STRATEGY_INTERFACE = "ctx-v1"

_ID_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
_PARAMETER_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_TIMEFRAME_RE = re.compile(r"^[1-9][0-9]*(?:m|h|d|w|M)$")
_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9._:/-]{0,63}$")

_TOP_LEVEL_FIELDS = {
    "schema",
    "schema_version",
    "id",
    "name",
    "description",
    "interface",
    "market",
    "timeframes",
    "universe",
    "risk",
    "parameters",
}


def _raise(
    code: str,
    message: str,
    *,
    bundle_path: str,
    path: str = "strategy.toml",
    line: int | None = None,
    column: int | None = None,
) -> NoReturn:
    raise BundleValidationError(
        (
            error(
                code,
                message,
                bundle_path=bundle_path,
                path=path,
                line=line,
                column=column,
            ),
        )
    )


def _unknown_fields(
    value: Mapping[str, Any],
    allowed: set[str],
    *,
    label: str,
    bundle_path: str,
) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown:
        _raise(
            "INVALID_MANIFEST_FIELD",
            f"{label} contains unknown field(s): {', '.join(unknown)}",
            bundle_path=bundle_path,
        )


def _required_table(
    data: Mapping[str, Any], key: str, *, bundle_path: str
) -> Mapping[str, Any]:
    value = data.get(key)
    if not isinstance(value, dict):
        _raise(
            "INVALID_MANIFEST_FIELD",
            f"{key} must be a TOML table",
            bundle_path=bundle_path,
        )
    return value


def _required_string(
    data: Mapping[str, Any], key: str, *, label: str, bundle_path: str
) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        _raise(
            "INVALID_MANIFEST_FIELD",
            f"{label}.{key} must be a non-empty string",
            bundle_path=bundle_path,
        )
    return value.strip()


def _string_list(
    value: Any,
    *,
    label: str,
    bundle_path: str,
    nonempty: bool = True,
) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        _raise(
            "INVALID_MANIFEST_FIELD",
            f"{label} must be an array of strings",
            bundle_path=bundle_path,
        )
    normalized = tuple(value)
    if nonempty and not normalized:
        _raise(
            "INVALID_MANIFEST_FIELD",
            f"{label} must not be empty",
            bundle_path=bundle_path,
        )
    if len(set(normalized)) != len(normalized):
        _raise(
            "INVALID_MANIFEST_FIELD",
            f"{label} must not contain duplicates",
            bundle_path=bundle_path,
        )
    return normalized


def _parse_market(data: Mapping[str, Any], *, bundle_path: str) -> MarketContract:
    value = _required_table(data, "market", bundle_path=bundle_path)
    _unknown_fields(value, {"supported", "default"}, label="market", bundle_path=bundle_path)
    supported = _string_list(
        value.get("supported"), label="market.supported", bundle_path=bundle_path
    )
    if any(item not in {"spot", "futures"} for item in supported):
        _raise(
            "INVALID_MANIFEST_FIELD",
            "market.supported only accepts 'spot' and 'futures'",
            bundle_path=bundle_path,
        )
    default = _required_string(value, "default", label="market", bundle_path=bundle_path)
    if default not in supported:
        _raise(
            "INVALID_MANIFEST_FIELD",
            "market.default must be included in market.supported",
            bundle_path=bundle_path,
        )
    return MarketContract(supported=supported, default=default)


def _parse_timeframes(
    data: Mapping[str, Any], *, bundle_path: str
) -> TimeframeContract:
    value = _required_table(data, "timeframes", bundle_path=bundle_path)
    _unknown_fields(
        value, {"supported", "default"}, label="timeframes", bundle_path=bundle_path
    )
    supported = _string_list(
        value.get("supported"),
        label="timeframes.supported",
        bundle_path=bundle_path,
    )
    if any(not _TIMEFRAME_RE.fullmatch(item) for item in supported):
        _raise(
            "INVALID_MANIFEST_FIELD",
            "timeframes.supported contains a non-canonical interval",
            bundle_path=bundle_path,
        )
    default = _required_string(
        value, "default", label="timeframes", bundle_path=bundle_path
    )
    if default not in supported:
        _raise(
            "INVALID_MANIFEST_FIELD",
            "timeframes.default must be included in timeframes.supported",
            bundle_path=bundle_path,
        )
    return TimeframeContract(supported=supported, default=default)


def _parse_universe(
    data: Mapping[str, Any], *, bundle_path: str
) -> UniverseContract:
    value = _required_table(data, "universe", bundle_path=bundle_path)
    _unknown_fields(
        value,
        {"configurable", "default", "min_size", "max_size"},
        label="universe",
        bundle_path=bundle_path,
    )
    configurable = value.get("configurable")
    if type(configurable) is not bool:
        _raise(
            "INVALID_MANIFEST_FIELD",
            "universe.configurable must be a boolean",
            bundle_path=bundle_path,
        )
    default = _string_list(
        value.get("default"), label="universe.default", bundle_path=bundle_path
    )
    if any(item != item.upper() or not _SYMBOL_RE.fullmatch(item) for item in default):
        _raise(
            "INVALID_MANIFEST_FIELD",
            "universe.default symbols must be uppercase canonical strings",
            bundle_path=bundle_path,
        )
    min_size = value.get("min_size")
    max_size = value.get("max_size")
    if type(min_size) is not int or min_size < 1:
        _raise(
            "INVALID_MANIFEST_FIELD",
            "universe.min_size must be an integer >= 1",
            bundle_path=bundle_path,
        )
    if type(max_size) is not int or max_size < min_size:
        _raise(
            "INVALID_MANIFEST_FIELD",
            "universe.max_size must be an integer >= min_size",
            bundle_path=bundle_path,
        )
    if not min_size <= len(default) <= max_size:
        _raise(
            "INVALID_MANIFEST_FIELD",
            "universe.default size must be inside min_size/max_size",
            bundle_path=bundle_path,
        )
    return UniverseContract(
        configurable=configurable,
        default=default,
        min_size=min_size,
        max_size=max_size,
    )


def _parse_risk(data: Mapping[str, Any], *, bundle_path: str) -> RiskDeclaration:
    value = _required_table(data, "risk", bundle_path=bundle_path)
    _unknown_fields(
        value, {"mode", "clip_policy"}, label="risk", bundle_path=bundle_path
    )
    mode = _required_string(value, "mode", label="risk", bundle_path=bundle_path)
    clip_policy = _required_string(
        value, "clip_policy", label="risk", bundle_path=bundle_path
    )
    if mode not in {"dynamic", "guardrail_only"}:
        _raise(
            "INVALID_MANIFEST_FIELD",
            "risk.mode must be 'dynamic' or 'guardrail_only'",
            bundle_path=bundle_path,
        )
    if clip_policy not in {"auto", "all_or_none"}:
        _raise(
            "INVALID_MANIFEST_FIELD",
            "risk.clip_policy must be 'auto' or 'all_or_none'",
            bundle_path=bundle_path,
        )
    return RiskDeclaration(mode=mode, clip_policy=clip_policy)


def _number(
    value: Any, *, label: str, integer: bool, bundle_path: str
) -> int | float:
    valid = type(value) is int if integer else isinstance(value, (int, float)) and not isinstance(value, bool)
    if not valid or not math.isfinite(float(value)):
        expected = "an integer" if integer else "a finite number"
        _raise(
            "INVALID_PARAMETER_SCHEMA",
            f"{label} must be {expected}",
            bundle_path=bundle_path,
        )
    return value


def _parse_parameter(
    name: str, value: Any, *, bundle_path: str
) -> ParameterSpec:
    label = f"parameters.{name}"
    if not _PARAMETER_RE.fullmatch(name):
        _raise(
            "INVALID_PARAMETER_SCHEMA",
            f"invalid parameter name: {name!r}",
            bundle_path=bundle_path,
        )
    if not isinstance(value, dict):
        _raise(
            "INVALID_PARAMETER_SCHEMA",
            f"{label} must be a TOML table",
            bundle_path=bundle_path,
        )
    parameter_type = _required_string(
        value, "type", label=label, bundle_path=bundle_path
    )
    title = _required_string(value, "title", label=label, bundle_path=bundle_path)
    description = value.get("description", "")
    if not isinstance(description, str):
        _raise(
            "INVALID_PARAMETER_SCHEMA",
            f"{label}.description must be a string",
            bundle_path=bundle_path,
        )
    if "default" not in value:
        _raise(
            "INVALID_PARAMETER_SCHEMA",
            f"{label}.default is required",
            bundle_path=bundle_path,
        )
    default = value["default"]
    common = {"type", "title", "description", "default"}

    if parameter_type in {"integer", "number"}:
        allowed = common | {"minimum", "maximum", "step"}
        _unknown_fields(value, allowed, label=label, bundle_path=bundle_path)
        integer = parameter_type == "integer"
        default = _number(
            default, label=f"{label}.default", integer=integer, bundle_path=bundle_path
        )
        minimum = (
            _number(
                value["minimum"],
                label=f"{label}.minimum",
                integer=integer,
                bundle_path=bundle_path,
            )
            if "minimum" in value
            else None
        )
        maximum = (
            _number(
                value["maximum"],
                label=f"{label}.maximum",
                integer=integer,
                bundle_path=bundle_path,
            )
            if "maximum" in value
            else None
        )
        step = (
            _number(
                value["step"],
                label=f"{label}.step",
                integer=integer,
                bundle_path=bundle_path,
            )
            if "step" in value
            else None
        )
        if minimum is not None and maximum is not None and minimum > maximum:
            _raise(
                "INVALID_PARAMETER_SCHEMA",
                f"{label}.minimum must be <= maximum",
                bundle_path=bundle_path,
            )
        if step is not None and step <= 0:
            _raise(
                "INVALID_PARAMETER_SCHEMA",
                f"{label}.step must be > 0",
                bundle_path=bundle_path,
            )
        if minimum is not None and default < minimum:
            _raise(
                "INVALID_PARAMETER_SCHEMA",
                f"{label}.default is below minimum",
                bundle_path=bundle_path,
            )
        if maximum is not None and default > maximum:
            _raise(
                "INVALID_PARAMETER_SCHEMA",
                f"{label}.default is above maximum",
                bundle_path=bundle_path,
            )
        return ParameterSpec(
            name=name,
            type=parameter_type,
            title=title,
            description=description,
            default=default,
            minimum=minimum,
            maximum=maximum,
            step=step,
        )

    if parameter_type == "boolean":
        _unknown_fields(value, common, label=label, bundle_path=bundle_path)
        if type(default) is not bool:
            _raise(
                "INVALID_PARAMETER_SCHEMA",
                f"{label}.default must be a boolean",
                bundle_path=bundle_path,
            )
        return ParameterSpec(
            name=name,
            type=parameter_type,
            title=title,
            description=description,
            default=default,
        )

    if parameter_type == "string":
        allowed = common | {"min_length", "max_length"}
        _unknown_fields(value, allowed, label=label, bundle_path=bundle_path)
        if not isinstance(default, str):
            _raise(
                "INVALID_PARAMETER_SCHEMA",
                f"{label}.default must be a string",
                bundle_path=bundle_path,
            )
        min_length = value.get("min_length")
        max_length = value.get("max_length")
        if min_length is not None and (type(min_length) is not int or min_length < 0):
            _raise(
                "INVALID_PARAMETER_SCHEMA",
                f"{label}.min_length must be an integer >= 0",
                bundle_path=bundle_path,
            )
        if max_length is not None and (type(max_length) is not int or max_length < 0):
            _raise(
                "INVALID_PARAMETER_SCHEMA",
                f"{label}.max_length must be an integer >= 0",
                bundle_path=bundle_path,
            )
        if min_length is not None and max_length is not None and min_length > max_length:
            _raise(
                "INVALID_PARAMETER_SCHEMA",
                f"{label}.min_length must be <= max_length",
                bundle_path=bundle_path,
            )
        if min_length is not None and len(default) < min_length:
            _raise(
                "INVALID_PARAMETER_SCHEMA",
                f"{label}.default is shorter than min_length",
                bundle_path=bundle_path,
            )
        if max_length is not None and len(default) > max_length:
            _raise(
                "INVALID_PARAMETER_SCHEMA",
                f"{label}.default is longer than max_length",
                bundle_path=bundle_path,
            )
        return ParameterSpec(
            name=name,
            type=parameter_type,
            title=title,
            description=description,
            default=default,
            min_length=min_length,
            max_length=max_length,
        )

    if parameter_type == "enum":
        allowed = common | {"choices"}
        _unknown_fields(value, allowed, label=label, bundle_path=bundle_path)
        choices = _string_list(
            value.get("choices"), label=f"{label}.choices", bundle_path=bundle_path
        )
        if not isinstance(default, str) or default not in choices:
            _raise(
                "INVALID_PARAMETER_SCHEMA",
                f"{label}.default must be included in choices",
                bundle_path=bundle_path,
            )
        return ParameterSpec(
            name=name,
            type=parameter_type,
            title=title,
            description=description,
            default=default,
            choices=choices,
        )

    _raise(
        "INVALID_PARAMETER_SCHEMA",
        f"{label}.type is unsupported: {parameter_type!r}",
        bundle_path=bundle_path,
    )


def parse_strategy_manifest(raw: bytes, *, bundle_path: str = "") -> StrategyManifest:
    """Parse exact manifest bytes and reject any v1 contract drift."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        _raise(
            "INVALID_UTF8",
            f"strategy.toml must be UTF-8: {exc}",
            bundle_path=bundle_path,
        )
    if text.startswith("\ufeff"):
        _raise(
            "INVALID_UTF8",
            "strategy.toml must be UTF-8 without a byte-order mark",
            bundle_path=bundle_path,
        )
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        _raise(
            "MANIFEST_INVALID_TOML",
            str(exc),
            bundle_path=bundle_path,
            line=getattr(exc, "lineno", None),
            column=getattr(exc, "colno", None),
        )
    _unknown_fields(data, _TOP_LEVEL_FIELDS, label="manifest", bundle_path=bundle_path)

    schema = data.get("schema")
    if schema != STRATEGY_BUNDLE_SCHEMA:
        _raise(
            "MANIFEST_SCHEMA_UNSUPPORTED",
            f"schema must be {STRATEGY_BUNDLE_SCHEMA!r}",
            bundle_path=bundle_path,
        )
    schema_version = data.get("schema_version")
    if type(schema_version) is not int or schema_version != STRATEGY_BUNDLE_SCHEMA_VERSION:
        _raise(
            "MANIFEST_SCHEMA_UNSUPPORTED",
            f"unsupported strategy manifest schema_version: {schema_version!r}",
            bundle_path=bundle_path,
        )
    strategy_id = data.get("id")
    if not isinstance(strategy_id, str) or not _ID_RE.fullmatch(strategy_id):
        _raise(
            "INVALID_STRATEGY_ID",
            "id must be a 1-64 character lowercase alphanumeric/hyphen slug",
            bundle_path=bundle_path,
        )
    name = _required_string(data, "name", label="manifest", bundle_path=bundle_path)
    description = data.get("description", "")
    if not isinstance(description, str):
        _raise(
            "INVALID_MANIFEST_FIELD",
            "description must be a string",
            bundle_path=bundle_path,
        )
    interface = data.get("interface")
    if interface != STRATEGY_INTERFACE:
        _raise(
            "INVALID_MANIFEST_FIELD",
            f"interface must be {STRATEGY_INTERFACE!r}",
            bundle_path=bundle_path,
        )
    raw_parameters = _required_table(data, "parameters", bundle_path=bundle_path)
    parameters = {
        parameter_name: _parse_parameter(
            parameter_name,
            parameter_value,
            bundle_path=bundle_path,
        )
        for parameter_name, parameter_value in raw_parameters.items()
    }
    return StrategyManifest(
        schema=schema,
        schema_version=schema_version,
        id=strategy_id,
        name=name,
        description=description.strip(),
        interface=interface,
        market=_parse_market(data, bundle_path=bundle_path),
        timeframes=_parse_timeframes(data, bundle_path=bundle_path),
        universe=_parse_universe(data, bundle_path=bundle_path),
        risk=_parse_risk(data, bundle_path=bundle_path),
        parameters=parameters,
    )
