"""Discover canonical Bundle directories and legacy top-level strategy files."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .contracts import BundleDescriptor, BundleDiagnostic, StrategyManifest
from .diagnostics import BundleChangedError, BundleValidationError, error, warning
from .freeze import freeze_strategy_bundle
from .identity import legacy_strategy_id
from .manifest import parse_strategy_manifest
from .validation import inspect_bundle_layout


def _best_effort_manifest(bundle: Path) -> StrategyManifest | None:
    path = bundle / "strategy.toml"
    if not path.is_file() or path.is_symlink():
        return None
    try:
        return parse_strategy_manifest(path.read_bytes(), bundle_path=bundle.name)
    except (OSError, BundleValidationError):
        return None


def _best_effort_metadata(bundle: Path) -> tuple[str, int, int]:
    layout = inspect_bundle_layout(bundle)
    size = 0
    count = 0
    latest = 0
    for relative in layout.runtime_paths:
        try:
            info = (bundle / Path(relative)).lstat()
        except OSError:
            continue
        size += int(info.st_size)
        count += 1
        latest = max(latest, int(info.st_mtime_ns))
    modified = (
        datetime.fromtimestamp(latest / 1_000_000_000, timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
        if latest
        else ""
    )
    return modified, size, count


def inspect_strategy_bundle(bundle: Path) -> BundleDescriptor:
    try:
        frozen = freeze_strategy_bundle(bundle)
    except BundleValidationError as exc:
        manifest = _best_effort_manifest(bundle)
        modified, size, count = _best_effort_metadata(bundle)
        return BundleDescriptor(
            strategy_id=manifest.id if manifest is not None else "",
            name=manifest.name if manifest is not None else bundle.name,
            description=manifest.description if manifest is not None else "",
            source_kind="bundle",
            interface=manifest.interface if manifest is not None else "ctx-v1",
            bundle_path=bundle.name,
            bundle_sha256="",
            modified_at=modified or None,
            size_bytes=size,
            runtime_file_count=count,
            ready=False,
            manifest=manifest,
            diagnostics=exc.diagnostics,
        )
    except BundleChangedError as exc:
        manifest = _best_effort_manifest(bundle)
        modified, size, count = _best_effort_metadata(bundle)
        diagnostic = error(
            exc.code,
            exc.message,
            bundle_path=bundle.name,
        )
        return BundleDescriptor(
            strategy_id=manifest.id if manifest is not None else "",
            name=manifest.name if manifest is not None else bundle.name,
            description=manifest.description if manifest is not None else "",
            source_kind="bundle",
            interface=manifest.interface if manifest is not None else "ctx-v1",
            bundle_path=bundle.name,
            bundle_sha256="",
            modified_at=modified or None,
            size_bytes=size,
            runtime_file_count=count,
            ready=False,
            manifest=manifest,
            diagnostics=(diagnostic,),
        )
    return BundleDescriptor(
        strategy_id=frozen.manifest.id,
        name=frozen.manifest.name,
        description=frozen.manifest.description,
        source_kind="bundle",
        interface=frozen.manifest.interface,
        bundle_path=frozen.bundle_path,
        bundle_sha256=frozen.snapshot.bundle_sha256,
        modified_at=frozen.modified_at,
        size_bytes=frozen.size_bytes,
        runtime_file_count=len(frozen.snapshot.files),
        ready=True,
        manifest=frozen.manifest,
        diagnostics=(
            warning(
                "RISK_DECLARATION_NOT_ENFORCED",
                "manifest risk declaration is frozen but the complete Gate is not active",
                bundle_path=frozen.bundle_path,
                path="strategy.toml",
            ),
        ),
    )


def _legacy_descriptor(item: dict[str, Any]) -> dict[str, Any]:
    source_path = str(item.get("path") or item.get("name") or "")
    source_sha256 = str(item.get("sourceSha256") or "")
    syntax_ok = bool(item.get("syntaxOk", False))
    syntax_error = item.get("syntaxError")
    diagnostics: list[dict[str, Any]] = []
    if syntax_error:
        diagnostics.append(
            BundleDiagnostic(
                code="PYTHON_SYNTAX_ERROR",
                severity="error",
                message=str(syntax_error.get("message") or "invalid legacy strategy"),
                bundle_path=source_path,
                path=source_path,
                line=syntax_error.get("line"),
                column=syntax_error.get("column"),
            ).to_dict()
        )
    return {
        **item,
        "strategyId": legacy_strategy_id(source_path),
        "sourceKind": "legacy-file",
        "interface": "script-facade-v1",
        "bundlePath": source_path,
        "bundleSha256": source_sha256,
        "runtimeFileCount": 1 if source_sha256 else 0,
        "ready": syntax_ok,
        "manifest": None,
        "diagnostics": diagnostics,
    }


def list_strategy_descriptors(*, root: Path | None = None) -> list[dict[str, Any]]:
    from ..local_strategies import STRATEGIES_ROOT, list_local_strategies

    strategy_root = root or STRATEGIES_ROOT
    strategy_root.mkdir(parents=True, exist_ok=True)
    bundles = [
        inspect_strategy_bundle(path)
        for path in sorted(strategy_root.iterdir(), key=lambda item: item.name.casefold())
        if path.is_dir() or path.is_symlink()
    ]
    by_id: dict[str, list[int]] = {}
    for index, descriptor in enumerate(bundles):
        if descriptor.strategy_id:
            by_id.setdefault(descriptor.strategy_id, []).append(index)
    for strategy_id, indexes in by_id.items():
        if len(indexes) < 2:
            continue
        for index in indexes:
            descriptor = bundles[index]
            duplicate = error(
                "DUPLICATE_STRATEGY_ID",
                f"strategy id is declared by multiple Bundles: {strategy_id}",
                bundle_path=descriptor.bundle_path,
                path="strategy.toml",
            )
            bundles[index] = replace(
                descriptor,
                ready=False,
                diagnostics=(*descriptor.diagnostics, duplicate),
            )
    bundle_values = [item.to_dict() for item in bundles]
    legacy_values = [
        _legacy_descriptor(item) for item in list_local_strategies(root=strategy_root)
    ]
    return sorted(
        [*bundle_values, *legacy_values],
        key=lambda item: (str(item.get("name") or "").casefold(), str(item.get("bundlePath"))),
    )
