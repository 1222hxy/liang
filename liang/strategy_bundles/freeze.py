"""Race-aware capture of complete Strategy Bundle runtime snapshots."""

from __future__ import annotations

import hashlib
import os
import stat
from datetime import datetime, timezone
from pathlib import Path

from .contracts import (
    BundleFileSnapshot,
    BundleSnapshot,
    FrozenStrategyBundle,
)
from .diagnostics import (
    BundleChangedError,
    BundleValidationError,
    BundleVersionMismatchError,
)
from .hashing import BUNDLE_HASH_ALGORITHM, compute_bundle_sha256
from .validation import _is_reparse, inspect_bundle_layout, validate_runtime_files


def _signature(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return (
        int(info.st_dev),
        int(info.st_ino),
        int(info.st_size),
        int(info.st_mtime_ns),
        int(getattr(info, "st_file_attributes", 0)),
    )


def _read_exact_file(path: Path, expected: os.stat_result) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise BundleChangedError(f"unable to open stable Bundle file {path.name}: {exc}") from exc
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or _signature(opened) != _signature(expected):
            raise BundleChangedError(f"Bundle file changed before read: {path.name}")
        chunks: list[bytes] = []
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
        after = os.fstat(descriptor)
        if _signature(after) != _signature(opened):
            raise BundleChangedError(f"Bundle file changed during read: {path.name}")
        return b"".join(chunks)
    finally:
        os.close(descriptor)


def _capture_once(bundle: Path) -> FrozenStrategyBundle:
    layout = inspect_bundle_layout(bundle)
    if layout.diagnostics:
        raise BundleValidationError(layout.diagnostics)
    before: dict[str, os.stat_result] = {}
    for relative in layout.runtime_paths:
        path = bundle / Path(relative)
        if _is_reparse(path):
            raise BundleChangedError(f"Bundle file became a reparse point: {relative}")
        try:
            info = path.lstat()
        except OSError as exc:
            raise BundleChangedError(f"Bundle file disappeared: {relative}: {exc}") from exc
        if not stat.S_ISREG(info.st_mode):
            raise BundleChangedError(f"Bundle runtime path is not a file: {relative}")
        before[relative] = info

    files = {
        relative: _read_exact_file(bundle / Path(relative), before[relative])
        for relative in layout.runtime_paths
    }
    after: dict[str, os.stat_result] = {}
    for relative in layout.runtime_paths:
        path = bundle / Path(relative)
        if _is_reparse(path):
            raise BundleChangedError(f"Bundle file became a reparse point: {relative}")
        try:
            info = path.lstat()
        except OSError as exc:
            raise BundleChangedError(f"Bundle file disappeared: {relative}: {exc}") from exc
        if _signature(info) != _signature(before[relative]):
            raise BundleChangedError(f"Bundle file changed after read: {relative}")
        after[relative] = info

    second_layout = inspect_bundle_layout(bundle)
    if second_layout.runtime_paths != layout.runtime_paths:
        raise BundleChangedError("Bundle runtime file set changed during freeze")
    if second_layout.diagnostics:
        raise BundleChangedError("Bundle layout changed during freeze")

    validation = validate_runtime_files(files, bundle_path=bundle.name)
    if validation.diagnostics or validation.manifest is None:
        raise BundleValidationError(validation.diagnostics)
    bundle_sha256 = compute_bundle_sha256(files)
    snapshots = tuple(
        BundleFileSnapshot(
            path=relative,
            size_bytes=len(files[relative]),
            sha256=hashlib.sha256(files[relative]).hexdigest(),
            content=files[relative],
        )
        for relative in layout.runtime_paths
    )
    modified_ns = max((item.st_mtime_ns for item in after.values()), default=0)
    modified_at = (
        datetime.fromtimestamp(modified_ns / 1_000_000_000, timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
        if modified_ns
        else None
    )
    return FrozenStrategyBundle(
        bundle_path=bundle.name,
        manifest=validation.manifest,
        snapshot=BundleSnapshot(
            schema_version=1,
            hash_algorithm=BUNDLE_HASH_ALGORITHM,
            bundle_sha256=bundle_sha256,
            files=snapshots,
        ),
        modified_at=modified_at,
        size_bytes=sum(item.size_bytes for item in snapshots),
    )


def freeze_strategy_bundle(
    bundle: Path,
    *,
    expected_bundle_sha256: str | None = None,
    attempts: int = 3,
) -> FrozenStrategyBundle:
    """Validate and freeze one Bundle before a task can be queued."""
    if attempts < 1:
        raise ValueError("attempts must be >= 1")
    last_change: BundleChangedError | None = None
    for _attempt in range(attempts):
        try:
            frozen = _capture_once(Path(bundle))
        except BundleChangedError as exc:
            last_change = exc
            continue
        if (
            expected_bundle_sha256 is not None
            and frozen.snapshot.bundle_sha256 != expected_bundle_sha256
        ):
            raise BundleVersionMismatchError(
                expected_bundle_sha256,
                frozen.snapshot.bundle_sha256,
            )
        return frozen
    raise last_change or BundleChangedError("Strategy Bundle could not be read stably")
