"""Deterministic Strategy Bundle hashing."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping


BUNDLE_HASH_ALGORITHM = "liang-bundle-sha256-v1"
_BUNDLE_HASH_PREFIX = b"liang-strategy-bundle-v1\0"


def compute_bundle_sha256(files: Mapping[str, bytes]) -> str:
    """Hash sorted POSIX paths, byte lengths, and exact file bytes."""
    digest = hashlib.sha256()
    digest.update(_BUNDLE_HASH_PREFIX)
    for path in sorted(files, key=lambda value: value.encode("utf-8")):
        path_bytes = path.encode("utf-8")
        content = files[path]
        digest.update(len(path_bytes).to_bytes(4, "big"))
        digest.update(path_bytes)
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    return digest.hexdigest()
