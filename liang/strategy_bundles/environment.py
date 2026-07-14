"""Deterministic execution-environment identity for Strategy Bundle reports."""

from __future__ import annotations

from functools import lru_cache
import hashlib
from importlib import metadata
import json
import platform
import sys
from typing import Any

from liang.strategy import SDK_VERSION


@lru_cache(maxsize=8)
def environment_fingerprint(loader_policy_version: str) -> dict[str, Any]:
    packages: dict[str, str] = {}
    for distribution in metadata.distributions():
        name = str(distribution.metadata.get("Name") or "").strip().lower()
        if name:
            packages[name] = str(distribution.version)
    facts = {
        "pythonImplementation": platform.python_implementation(),
        "pythonVersion": platform.python_version(),
        "pythonCacheTag": sys.implementation.cache_tag,
        "sdkVersion": SDK_VERSION,
        "loaderPolicyVersion": str(loader_policy_version),
        "installedDistributions": [
            {"name": name, "version": packages[name]}
            for name in sorted(packages)
        ],
    }
    encoded = json.dumps(
        facts,
        allow_nan=False,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return {
        **facts,
        "algorithm": "sha256",
        "sha256": hashlib.sha256(encoded).hexdigest(),
    }


__all__ = ["environment_fingerprint"]
