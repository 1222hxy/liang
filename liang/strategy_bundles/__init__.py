"""Strategy Bundle discovery, validation, hashing, and freezing."""

from .contracts import (
    BundleDescriptor,
    BundleDiagnostic,
    BundleFileSnapshot,
    BundleSnapshot,
    FrozenStrategyBundle,
    StrategyManifest,
)
from .diagnostics import (
    BundleChangedError,
    BundleValidationError,
    BundleVersionMismatchError,
)
from .discovery import list_strategy_descriptors
from .freeze import freeze_strategy_bundle
from .hashing import BUNDLE_HASH_ALGORITHM, compute_bundle_sha256
from .manifest import parse_strategy_manifest

__all__ = [
    "BUNDLE_HASH_ALGORITHM",
    "BundleChangedError",
    "BundleDescriptor",
    "BundleDiagnostic",
    "BundleFileSnapshot",
    "BundleSnapshot",
    "BundleValidationError",
    "BundleVersionMismatchError",
    "FrozenStrategyBundle",
    "StrategyManifest",
    "compute_bundle_sha256",
    "freeze_strategy_bundle",
    "list_strategy_descriptors",
    "parse_strategy_manifest",
]
