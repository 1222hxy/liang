"""Load a frozen ctx-v1 Bundle into the standard imperative runtime."""

from __future__ import annotations

import base64
import builtins
import hashlib
import importlib.abc
import importlib.util
import inspect
import sys
import types
import uuid
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from ..backtest.engine.runtime.strategies_runtime import RuntimeStrategy
from .contracts import BundleSnapshot
from .diagnostics import BundleValidationError, error
from .environment import environment_fingerprint
from .hashing import BUNDLE_HASH_ALGORITHM, compute_bundle_sha256
from .validation import is_forbidden_runtime_import, validate_runtime_files


LOADER_POLICY_VERSION = "ctx-v1-imports-2"
_SAFE_BUILTINS = (
    "abs",
    "all",
    "any",
    "bool",
    "bytes",
    "callable",
    "chr",
    "classmethod",
    "complex",
    "dict",
    "divmod",
    "enumerate",
    "filter",
    "float",
    "format",
    "frozenset",
    "hash",
    "hex",
    "int",
    "isinstance",
    "issubclass",
    "iter",
    "len",
    "list",
    "map",
    "max",
    "min",
    "next",
    "oct",
    "ord",
    "pow",
    "print",
    "property",
    "range",
    "repr",
    "reversed",
    "round",
    "set",
    "slice",
    "sorted",
    "staticmethod",
    "str",
    "sum",
    "super",
    "tuple",
    "zip",
    "Exception",
    "ValueError",
    "TypeError",
    "KeyError",
    "IndexError",
    "RuntimeError",
    "ZeroDivisionError",
    "ArithmeticError",
    "StopIteration",
    "AttributeError",
    "NotImplementedError",
)


def deep_freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): deep_freeze(item) for key, item in value.items()})
    if isinstance(value, list | tuple):
        return tuple(deep_freeze(item) for item in value)
    if value is None or type(value) in {str, int, float, bool}:
        return value
    raise TypeError(f"strategy parameters contain unsupported type {type(value).__name__}")


def _snapshot_bytes(snapshot: Mapping[str, Any] | BundleSnapshot) -> tuple[dict[str, bytes], str]:
    if isinstance(snapshot, BundleSnapshot):
        return {item.path: item.content for item in snapshot.files}, snapshot.bundle_sha256
    if not isinstance(snapshot, Mapping):
        raise TypeError("bundleSnapshot must be an object")
    if snapshot.get("hashAlgorithm") != BUNDLE_HASH_ALGORITHM:
        raise ValueError("unsupported Bundle hash algorithm")
    expected = str(snapshot.get("bundleSha256") or "")
    files: dict[str, bytes] = {}
    raw_files = snapshot.get("files")
    if not isinstance(raw_files, list):
        raise ValueError("bundleSnapshot.files must be an array")
    for item in raw_files:
        if not isinstance(item, Mapping):
            raise ValueError("bundleSnapshot file must be an object")
        path = str(item.get("path") or "")
        if path in files or not (
            path in {"strategy.toml", "strategy.py"}
            or path.startswith("lib/") and path.endswith(".py")
        ):
            raise ValueError(f"invalid Bundle snapshot path: {path!r}")
        try:
            content = base64.b64decode(str(item.get("contentBase64") or ""), validate=True)
        except ValueError as exc:
            raise ValueError(f"invalid Base64 for Bundle file {path}") from exc
        if item.get("sizeBytes") != len(content):
            raise ValueError(f"Bundle file size mismatch: {path}")
        if item.get("sha256") != hashlib.sha256(content).hexdigest():
            raise ValueError(f"Bundle file hash mismatch: {path}")
        files[path] = content
    actual = compute_bundle_sha256(files)
    if not expected or actual != expected:
        raise ValueError("Bundle snapshot hash mismatch")
    return files, actual


class _SourceLoader(importlib.abc.Loader):
    def __init__(
        self,
        fullname: str,
        path: str,
        source: bytes,
        safe_builtins: dict[str, Any],
        is_package: bool,
    ) -> None:
        self.fullname = fullname
        self.path = path
        self.source = source
        self.safe_builtins = safe_builtins
        self.is_package = is_package

    def create_module(self, spec: Any) -> None:
        return None

    def exec_module(self, module: types.ModuleType) -> None:
        module.__dict__["__builtins__"] = self.safe_builtins
        code = compile(self.source.decode("utf-8"), self.path, "exec")
        exec(code, module.__dict__)  # noqa: S102 - validated frozen source and guarded builtins


class _BundleFinder(importlib.abc.MetaPathFinder):
    def __init__(
        self,
        sources: Mapping[str, tuple[str, bytes, bool]],
        safe_builtins: dict[str, Any],
    ) -> None:
        self.sources = dict(sources)
        self.safe_builtins = safe_builtins

    def find_spec(
        self,
        fullname: str,
        path: Any = None,
        target: Any = None,
    ) -> Any:
        item = self.sources.get(fullname)
        if item is None:
            return None
        relative, source, is_package = item
        loader = _SourceLoader(
            fullname,
            relative,
            source,
            self.safe_builtins,
            is_package,
        )
        return importlib.util.spec_from_loader(fullname, loader, is_package=is_package)


class _LoadedNamespace:
    def __init__(self, files: Mapping[str, bytes], bundle_sha256: str) -> None:
        self.name = f"_liang_bundle_{bundle_sha256[:12]}_{uuid.uuid4().hex}"
        self._module_names: set[str] = set()
        self._finder: _BundleFinder | None = None
        safe = self._safe_builtins()
        sources: dict[str, tuple[str, bytes, bool]] = {
            f"{self.name}.strategy": ("strategy.py", files["strategy.py"], False)
        }
        packages = {self.name, f"{self.name}.lib"}
        for path, source in files.items():
            if not path.startswith("lib/"):
                continue
            parts = path[:-3].split("/")
            is_package = parts[-1] == "__init__"
            module_parts = parts[:-1] if is_package else parts
            fullname = f"{self.name}." + ".".join(module_parts)
            sources[fullname] = (path, source, is_package)
            for index in range(1, len(module_parts)):
                packages.add(f"{self.name}." + ".".join(module_parts[:index]))
        explicit_packages = {name for name, item in sources.items() if item[2]}
        for package in sorted(packages - explicit_packages):
            module = types.ModuleType(package)
            module.__package__ = package
            module.__path__ = []  # type: ignore[attr-defined]
            spec = importlib.util.spec_from_loader(package, loader=None, is_package=True)
            module.__spec__ = spec
            sys.modules[package] = module
            self._module_names.add(package)
        self._finder = _BundleFinder(sources, safe)
        sys.meta_path.insert(0, self._finder)

    def _safe_builtins(self) -> dict[str, Any]:
        namespace = self.name

        def guarded_import(
            name: str,
            globals: Mapping[str, Any] | None = None,
            locals: Mapping[str, Any] | None = None,
            fromlist: tuple[str, ...] = (),
            level: int = 0,
        ) -> Any:
            if level:
                package = str((globals or {}).get("__package__") or "")
                absolute = importlib.util.resolve_name(f"{'.' * level}{name}", package)
                if absolute != f"{namespace}.lib" and not absolute.startswith(
                    f"{namespace}.lib."
                ):
                    raise ImportError("relative imports must remain under .lib")
                return builtins.__import__(name, globals, locals, fromlist, level)
            if is_forbidden_runtime_import(name):
                raise ImportError(
                    f"importing {name!r} is not allowed in ctx-v1 strategies"
                )
            return builtins.__import__(name, globals, locals, fromlist, level)

        value = {
            name: getattr(builtins, name)
            for name in _SAFE_BUILTINS
            if hasattr(builtins, name)
        }
        value["__import__"] = guarded_import
        value["__build_class__"] = builtins.__build_class__
        return value

    def load_entrypoint(self) -> types.ModuleType:
        fullname = f"{self.name}.strategy"
        module = importlib.import_module(fullname)
        self._module_names.update(
            name for name in sys.modules if name == self.name or name.startswith(f"{self.name}.")
        )
        return module

    def close(self) -> None:
        if self._finder is not None:
            try:
                sys.meta_path.remove(self._finder)
            except ValueError:
                pass
            self._finder = None
        for name in sorted(self._module_names, reverse=True):
            sys.modules.pop(name, None)
        self._module_names.clear()


class BundleStrategy(RuntimeStrategy):
    """Internal adapter from fixed ctx-v1 functions to ``RuntimeStrategy``."""

    is_bundle_strategy = True

    def __init__(
        self,
        *,
        namespace: _LoadedNamespace,
        module: types.ModuleType,
        params: Mapping[str, Any],
        strategy_id: str,
        strategy_name: str,
        market: str,
        risk_mode: str,
        risk_clip_policy: str,
        bundle_sha256: str,
        execution_environment: Mapping[str, Any],
    ) -> None:
        self._namespace = namespace
        self._initialize = module.initialize
        self._on_bar = module.on_bar
        self._on_order_update = getattr(module, "on_order_update", None)
        self._on_fill = getattr(module, "on_fill", None)
        self.params = deep_freeze(params)
        self.id = strategy_id
        self.name = strategy_name
        self.market = market
        self.risk_mode = risk_mode
        self.risk_clip_policy = risk_clip_policy
        self.bundle_sha256 = bundle_sha256
        self.execution_environment = deep_freeze(execution_environment)
        self._initialized = False

    def prepare(self, bars: list[dict[str, Any]]) -> None:
        """Internal runner hook; the Bundle never receives the bar array."""

    def initialize_context(self, ctx: Any) -> None:
        if self._initialized:
            return
        if self._on_order_update is not None:
            ctx.on("order_update", self._on_order_update)
        if self._on_fill is not None:
            ctx.on("fill", self._on_fill)
        self._initialize(ctx)
        self._initialized = True

    def on_bar(self, ctx: Any) -> None:
        self.initialize_context(ctx)
        self._on_bar(ctx)

    def indicator_series(self) -> dict[str, list[float | None]]:
        return {}

    def reset_for_resume(self) -> None:
        self._initialized = False

    def checkpoint_runtime_state(self) -> dict[str, Any]:
        return {"version": 1}

    def restore_runtime_state(self, snapshot: dict[str, Any]) -> None:
        if snapshot != {"version": 1}:
            raise ValueError("unsupported Bundle strategy checkpoint version")

    def close(self) -> None:
        self._namespace.close()

    def __del__(self) -> None:
        self.close()


def load_bundle_strategy(
    *,
    bundle_snapshot: Mapping[str, Any] | BundleSnapshot,
    params: Mapping[str, Any],
    strategy_id: str,
    strategy_name: str,
    market: str,
) -> BundleStrategy:
    files, bundle_sha256 = _snapshot_bytes(bundle_snapshot)
    validation = validate_runtime_files(files, bundle_path=strategy_id)
    if validation.diagnostics or validation.manifest is None:
        raise BundleValidationError(validation.diagnostics)
    if validation.manifest.id != strategy_id:
        raise ValueError("Bundle manifest id differs from frozen strategyId")
    if market not in validation.manifest.market.supported:
        raise ValueError("requested market is not supported by the Strategy Bundle")
    resolved_params = validation.manifest.resolved_params(params)
    namespace = _LoadedNamespace(files, bundle_sha256)
    try:
        module = namespace.load_entrypoint()
        _validate_loaded_entrypoints(module, strategy_id=strategy_id)
        return BundleStrategy(
            namespace=namespace,
            module=module,
            params=resolved_params,
            strategy_id=strategy_id,
            strategy_name=strategy_name,
            market=market,
            risk_mode=validation.manifest.risk.mode,
            risk_clip_policy=validation.manifest.risk.clip_policy,
            bundle_sha256=bundle_sha256,
            execution_environment=environment_fingerprint(
                LOADER_POLICY_VERSION
            ),
        )
    except ModuleNotFoundError as exc:
        namespace.close()
        missing = str(exc.name or "unknown")
        raise BundleValidationError((
            error(
                "DEPENDENCY_UNAVAILABLE",
                f"installed Python dependency is unavailable: {missing}",
                bundle_path=strategy_id,
                path="strategy.py",
                details={"module": missing, "package": missing.split(".", 1)[0]},
            ),
        )) from exc
    except Exception:
        namespace.close()
        raise


def _validate_loaded_entrypoints(
    module: types.ModuleType,
    *,
    strategy_id: str,
) -> None:
    expected = {
        "initialize": 1,
        "on_bar": 1,
        "on_order_update": 2,
        "on_fill": 2,
    }
    diagnostics = []
    for name, argument_count in expected.items():
        callback = getattr(module, name, None)
        if callback is None and name in {"on_order_update", "on_fill"}:
            continue
        valid = callable(callback) and not (
            inspect.iscoroutinefunction(callback)
            or inspect.isasyncgenfunction(callback)
            or inspect.isgeneratorfunction(callback)
        )
        if valid:
            try:
                signature = inspect.signature(callback)
            except (TypeError, ValueError):
                valid = False
            else:
                parameters = tuple(signature.parameters.values())
                valid = len(parameters) == argument_count and all(
                    item.kind
                    in {
                        inspect.Parameter.POSITIONAL_ONLY,
                        inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    }
                    and item.default is inspect.Parameter.empty
                    for item in parameters
                )
        if not valid:
            diagnostics.append(error(
                "INVALID_ENTRYPOINT_SIGNATURE",
                f"loaded entrypoint {name} differs from the ctx-v1 lifecycle policy",
                bundle_path=strategy_id,
                path="strategy.py",
            ))
    if diagnostics:
        raise BundleValidationError(tuple(diagnostics))


__all__ = [
    "LOADER_POLICY_VERSION",
    "BundleStrategy",
    "deep_freeze",
    "load_bundle_strategy",
]
