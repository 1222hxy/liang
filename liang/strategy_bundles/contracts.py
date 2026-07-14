"""Immutable public contracts for Strategy Bundle v1."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any, Mapping


CURRENT_RISK_ENFORCEMENT_STATUS = "enforced"
_RISK_ENFORCEMENT_STATUSES = {"declared-only", "enforced"}


@dataclass(frozen=True, slots=True)
class BundleDiagnostic:
    code: str
    severity: str
    message: str
    bundle_path: str = ""
    path: str = ""
    line: int | None = None
    column: int | None = None
    details: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "details", MappingProxyType(dict(self.details)))

    def with_bundle_path(self, bundle_path: str) -> BundleDiagnostic:
        return replace(self, bundle_path=bundle_path)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "bundlePath": self.bundle_path,
            "path": self.path,
            "line": self.line,
            "column": self.column,
            "details": dict(self.details),
        }


@dataclass(frozen=True, slots=True)
class MarketContract:
    supported: tuple[str, ...]
    default: str

    def to_dict(self) -> dict[str, Any]:
        return {"supported": list(self.supported), "default": self.default}


@dataclass(frozen=True, slots=True)
class TimeframeContract:
    supported: tuple[str, ...]
    default: str

    def to_dict(self) -> dict[str, Any]:
        return {"supported": list(self.supported), "default": self.default}


@dataclass(frozen=True, slots=True)
class UniverseContract:
    configurable: bool
    default: tuple[str, ...]
    min_size: int
    max_size: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "configurable": self.configurable,
            "default": list(self.default),
            "minSize": self.min_size,
            "maxSize": self.max_size,
        }


@dataclass(frozen=True, slots=True)
class RiskDeclaration:
    mode: str
    clip_policy: str

    def to_dict(
        self,
        *,
        enforcement_status: str = CURRENT_RISK_ENFORCEMENT_STATUS,
    ) -> dict[str, Any]:
        if enforcement_status not in _RISK_ENFORCEMENT_STATUSES:
            raise ValueError("unknown risk enforcement status")
        return {
            "mode": self.mode,
            "clipPolicy": self.clip_policy,
            "enforcementStatus": enforcement_status,
        }


@dataclass(frozen=True, slots=True)
class ParameterSpec:
    name: str
    type: str
    title: str
    default: str | int | float | bool
    description: str = ""
    minimum: int | float | None = None
    maximum: int | float | None = None
    step: int | float | None = None
    min_length: int | None = None
    max_length: int | None = None
    choices: tuple[str, ...] = ()

    def validate_value(self, value: Any) -> str | int | float | bool:
        import math

        if self.type == "integer":
            if type(value) is not int:
                raise TypeError(f"parameter {self.name!r} must be an integer")
        elif self.type == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"parameter {self.name!r} must be a number")
            if not math.isfinite(float(value)):
                raise ValueError(f"parameter {self.name!r} must be finite")
        elif self.type == "boolean":
            if type(value) is not bool:
                raise TypeError(f"parameter {self.name!r} must be a boolean")
        elif self.type == "string":
            if not isinstance(value, str):
                raise TypeError(f"parameter {self.name!r} must be a string")
            if self.min_length is not None and len(value) < self.min_length:
                raise ValueError(f"parameter {self.name!r} is shorter than min_length")
            if self.max_length is not None and len(value) > self.max_length:
                raise ValueError(f"parameter {self.name!r} is longer than max_length")
        elif self.type == "enum":
            if not isinstance(value, str) or value not in self.choices:
                raise ValueError(
                    f"parameter {self.name!r} must be one of {list(self.choices)!r}"
                )
        else:  # pragma: no cover - parser prevents this
            raise ValueError(f"unsupported parameter type: {self.type}")

        if self.type in {"integer", "number"}:
            number = float(value)
            if self.minimum is not None and number < float(self.minimum):
                raise ValueError(f"parameter {self.name!r} is below minimum")
            if self.maximum is not None and number > float(self.maximum):
                raise ValueError(f"parameter {self.name!r} is above maximum")
        return value

    def to_dict(self) -> dict[str, Any]:
        value: dict[str, Any] = {
            "type": self.type,
            "title": self.title,
            "default": self.default,
        }
        if self.description:
            value["description"] = self.description
        for key in ("minimum", "maximum", "step", "min_length", "max_length"):
            item = getattr(self, key)
            if item is not None:
                output_key = {
                    "min_length": "minLength",
                    "max_length": "maxLength",
                }.get(key, key)
                value[output_key] = item
        if self.choices:
            value["choices"] = list(self.choices)
        return value


@dataclass(frozen=True, slots=True)
class StrategyManifest:
    schema: str
    schema_version: int
    id: str
    name: str
    description: str
    interface: str
    market: MarketContract
    timeframes: TimeframeContract
    universe: UniverseContract
    risk: RiskDeclaration
    parameters: Mapping[str, ParameterSpec]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "parameters",
            MappingProxyType(dict(self.parameters)),
        )

    def resolved_params(self, overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
        values = {name: spec.default for name, spec in self.parameters.items()}
        supplied = dict(overrides or {})
        unknown = sorted(set(supplied) - set(self.parameters))
        if unknown:
            names = ", ".join(unknown)
            raise ValueError(f"unknown strategy parameter(s): {names}")
        for name, value in supplied.items():
            values[name] = self.parameters[name].validate_value(value)
        return values

    def to_dict(
        self,
        *,
        risk_enforcement_status: str = CURRENT_RISK_ENFORCEMENT_STATUS,
    ) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "schemaVersion": self.schema_version,
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "interface": self.interface,
            "market": self.market.to_dict(),
            "timeframes": self.timeframes.to_dict(),
            "universe": self.universe.to_dict(),
            "risk": self.risk.to_dict(enforcement_status=risk_enforcement_status),
            "parameters": {
                name: spec.to_dict() for name, spec in self.parameters.items()
            },
        }


@dataclass(frozen=True, slots=True)
class BundleFileSnapshot:
    path: str
    size_bytes: int
    sha256: str
    content: bytes = field(repr=False)

    def to_dict(self, *, include_content: bool = True) -> dict[str, Any]:
        import base64

        value: dict[str, Any] = {
            "path": self.path,
            "sizeBytes": self.size_bytes,
            "sha256": self.sha256,
        }
        if include_content:
            value["contentBase64"] = base64.b64encode(self.content).decode("ascii")
        return value


@dataclass(frozen=True, slots=True)
class BundleSnapshot:
    schema_version: int
    hash_algorithm: str
    bundle_sha256: str
    files: tuple[BundleFileSnapshot, ...]

    def to_dict(self, *, include_content: bool = True) -> dict[str, Any]:
        return {
            "schemaVersion": self.schema_version,
            "hashAlgorithm": self.hash_algorithm,
            "bundleSha256": self.bundle_sha256,
            "files": [
                item.to_dict(include_content=include_content) for item in self.files
            ],
        }


@dataclass(frozen=True, slots=True)
class FrozenStrategyBundle:
    bundle_path: str
    manifest: StrategyManifest
    snapshot: BundleSnapshot
    modified_at: str | None
    size_bytes: int


@dataclass(frozen=True, slots=True)
class BundleDescriptor:
    strategy_id: str
    name: str
    description: str
    source_kind: str
    interface: str
    bundle_path: str
    bundle_sha256: str
    modified_at: str | None
    size_bytes: int
    runtime_file_count: int
    ready: bool
    manifest: StrategyManifest | None
    diagnostics: tuple[BundleDiagnostic, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        manifest = self.manifest
        syntax_error = next(
            (item for item in self.diagnostics if item.severity == "error"),
            None,
        )
        default_market = manifest.market.default if manifest is not None else ""
        default_universe = list(manifest.universe.default) if manifest is not None else []
        strategy_config: dict[str, Any] = {}
        if default_market:
            strategy_config["market"] = default_market
        value = {
            "strategyId": self.strategy_id,
            "name": self.name,
            "description": self.description,
            "sourceKind": self.source_kind,
            "interface": self.interface,
            "bundlePath": self.bundle_path,
            "bundleSha256": self.bundle_sha256,
            "modifiedAt": self.modified_at,
            "sizeBytes": self.size_bytes,
            "runtimeFileCount": self.runtime_file_count,
            "ready": self.ready,
            "manifest": manifest.to_dict() if manifest is not None else None,
            "diagnostics": [item.to_dict() for item in self.diagnostics],
            # Compatibility aliases retained until the phase-F frontend migration.
            "id": self.strategy_id,
            "path": self.bundle_path,
            "sourceSha256": self.bundle_sha256,
            "docstring": self.description,
            "declaredUniverse": default_universe,
            "strategyConfig": strategy_config,
            "syntaxOk": self.ready,
            "syntaxError": (
                {
                    "message": syntax_error.message,
                    "line": syntax_error.line,
                    "column": syntax_error.column,
                }
                if syntax_error is not None
                else None
            ),
        }
        return value
