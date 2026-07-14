"""Static layout, Python, and capability validation for Strategy Bundles."""

from __future__ import annotations

import ast
import importlib.util
import keyword
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .contracts import BundleDiagnostic, StrategyManifest
from .diagnostics import BundleValidationError, error
from .manifest import parse_strategy_manifest


_BUNDLE_DIR_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$")
_ALLOWED_ROOT_ENTRIES = {"strategy.toml", "strategy.py", "lib", "tests", "fixtures"}
_FORBIDDEN_IMPORT_PREFIXES = (
    "aiohttp",
    "binance",
    "builtins",
    "ccxt",
    "ctypes",
    "httpx",
    "importlib",
    "os",
    "pathlib",
    "pip",
    "requests",
    "random",
    "setuptools",
    "shutil",
    "socket",
    "subprocess",
    "sys",
    "tempfile",
    "time",
    "urllib",
    "websockets",
)
_FORBIDDEN_CALL_NAMES = {"__import__", "compile", "eval", "exec", "open"}


@dataclass(frozen=True, slots=True)
class BundleLayout:
    runtime_paths: tuple[str, ...]
    diagnostics: tuple[BundleDiagnostic, ...]


@dataclass(frozen=True, slots=True)
class RuntimeValidation:
    manifest: StrategyManifest | None
    diagnostics: tuple[BundleDiagnostic, ...]


def _is_reparse(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    attributes = getattr(info, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    junction = getattr(path, "is_junction", None)
    return path.is_symlink() or bool(attributes & reparse_flag) or (
        callable(junction) and junction()
    )


def _valid_module_part(value: str) -> bool:
    return value.isascii() and value.isidentifier() and not keyword.iskeyword(value)


def _scan_tree_for_reparse_and_collisions(
    root: Path,
    *,
    bundle_path: str,
    diagnostics: list[BundleDiagnostic],
) -> None:
    seen: dict[str, str] = {}
    pending = [root]
    while pending:
        directory = pending.pop()
        try:
            entries = list(os.scandir(directory))
        except OSError as exc:
            diagnostics.append(
                error(
                    "PATH_ESCAPE",
                    f"unable to inspect Bundle path: {exc}",
                    bundle_path=bundle_path,
                    path=directory.relative_to(root).as_posix(),
                )
            )
            continue
        for entry in entries:
            path = Path(entry.path)
            relative = path.relative_to(root).as_posix()
            folded = relative.casefold()
            previous = seen.get(folded)
            if previous is not None and previous != relative:
                diagnostics.append(
                    error(
                        "CASE_COLLISION",
                        f"case-insensitive path collision: {previous!r} and {relative!r}",
                        bundle_path=bundle_path,
                        path=relative,
                    )
                )
            else:
                seen[folded] = relative
            if entry.is_symlink() or _is_reparse(path):
                diagnostics.append(
                    error(
                        "REPARSE_POINT_REJECTED",
                        "symlinks, junctions, and reparse points are not allowed",
                        bundle_path=bundle_path,
                        path=relative,
                    )
                )
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    pending.append(path)
            except OSError as exc:
                diagnostics.append(
                    error(
                        "PATH_ESCAPE",
                        f"unable to inspect Bundle entry: {exc}",
                        bundle_path=bundle_path,
                        path=relative,
                    )
                )


def inspect_bundle_layout(bundle: Path) -> BundleLayout:
    bundle_path = bundle.name
    diagnostics: list[BundleDiagnostic] = []
    runtime_paths: list[str] = []
    if not _BUNDLE_DIR_RE.fullmatch(bundle_path):
        diagnostics.append(
            error(
                "PATH_ESCAPE",
                "Bundle directory must be an ASCII slug",
                bundle_path=bundle_path,
            )
        )
    if _is_reparse(bundle):
        diagnostics.append(
            error(
                "REPARSE_POINT_REJECTED",
                "Bundle root cannot be a symlink, junction, or reparse point",
                bundle_path=bundle_path,
            )
        )
        return BundleLayout(runtime_paths=(), diagnostics=tuple(diagnostics))
    if not bundle.is_dir():
        diagnostics.append(
            error(
                "PATH_ESCAPE",
                "Bundle path must be a directory",
                bundle_path=bundle_path,
            )
        )
        return BundleLayout(runtime_paths=(), diagnostics=tuple(diagnostics))

    _scan_tree_for_reparse_and_collisions(
        bundle,
        bundle_path=bundle_path,
        diagnostics=diagnostics,
    )
    try:
        root_entries = {entry.name: entry for entry in os.scandir(bundle)}
    except OSError as exc:
        diagnostics.append(
            error(
                "PATH_ESCAPE",
                f"unable to enumerate Bundle: {exc}",
                bundle_path=bundle_path,
            )
        )
        return BundleLayout(runtime_paths=(), diagnostics=tuple(diagnostics))

    for name in sorted(set(root_entries) - _ALLOWED_ROOT_ENTRIES):
        diagnostics.append(
            error(
                "UNEXPECTED_BUNDLE_ENTRY",
                f"unexpected Bundle root entry: {name}",
                bundle_path=bundle_path,
                path=name,
            )
        )

    for required, code in (
        ("strategy.toml", "MANIFEST_MISSING"),
        ("strategy.py", "ENTRYPOINT_MISSING"),
    ):
        entry = root_entries.get(required)
        if entry is None or not entry.is_file(follow_symlinks=False):
            diagnostics.append(
                error(
                    code,
                    f"required Bundle file is missing: {required}",
                    bundle_path=bundle_path,
                    path=required,
                )
            )
        elif not entry.is_symlink() and not _is_reparse(Path(entry.path)):
            runtime_paths.append(required)

    tests = root_entries.get("tests")
    has_test = False
    if tests is not None and tests.is_dir(follow_symlinks=False):
        for directory, dirnames, filenames in os.walk(tests.path, followlinks=False):
            dirnames[:] = sorted(dirnames)
            if any(name.startswith("test_") and name.endswith(".py") for name in filenames):
                has_test = True
                break
    if not has_test:
        diagnostics.append(
            error(
                "TESTS_MISSING",
                "tests/ must contain at least one test_*.py",
                bundle_path=bundle_path,
                path="tests",
            )
        )

    lib = root_entries.get("lib")
    if lib is not None:
        if not lib.is_dir(follow_symlinks=False):
            diagnostics.append(
                error(
                    "PATH_ESCAPE",
                    "lib must be a directory",
                    bundle_path=bundle_path,
                    path="lib",
                )
            )
        elif not lib.is_symlink() and not _is_reparse(Path(lib.path)):
            for directory, dirnames, filenames in os.walk(lib.path, followlinks=False):
                relative_directory = Path(directory).relative_to(bundle)
                valid_dirnames: list[str] = []
                for dirname in sorted(dirnames):
                    relative = (relative_directory / dirname).as_posix()
                    if not _valid_module_part(dirname):
                        diagnostics.append(
                            error(
                                "PATH_ESCAPE",
                                "lib directory names must be ASCII Python identifiers",
                                bundle_path=bundle_path,
                                path=relative,
                            )
                        )
                    else:
                        valid_dirnames.append(dirname)
                dirnames[:] = valid_dirnames
                for filename in sorted(filenames):
                    relative = (relative_directory / filename).as_posix()
                    path = bundle / relative
                    if path.is_symlink() or _is_reparse(path):
                        continue
                    if not filename.endswith(".py"):
                        diagnostics.append(
                            error(
                                "UNEXPECTED_BUNDLE_ENTRY",
                                "lib only accepts Python source files",
                                bundle_path=bundle_path,
                                path=relative,
                            )
                        )
                        continue
                    stem = filename[:-3]
                    if stem != "__init__" and not _valid_module_part(stem):
                        diagnostics.append(
                            error(
                                "PATH_ESCAPE",
                                "lib file names must be ASCII Python identifiers",
                                bundle_path=bundle_path,
                                path=relative,
                            )
                        )
                        continue
                    runtime_paths.append(relative)

    return BundleLayout(
        runtime_paths=tuple(sorted(set(runtime_paths), key=lambda item: item.encode("utf-8"))),
        diagnostics=tuple(diagnostics),
    )


def _validate_signature(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    expected_args: int,
    *,
    bundle_path: str,
) -> BundleDiagnostic | None:
    arguments = node.args
    positional = [*arguments.posonlyargs, *arguments.args]
    invalid = (
        isinstance(node, ast.AsyncFunctionDef)
        or bool(node.decorator_list)
        or _function_contains_yield(node)
        or len(positional) != expected_args
        or bool(arguments.vararg)
        or bool(arguments.kwarg)
        or bool(arguments.kwonlyargs)
        or bool(arguments.defaults)
    )
    if not invalid:
        return None
    return error(
        "INVALID_ENTRYPOINT_SIGNATURE",
        f"{node.name} must be a plain synchronous non-generator function with "
        f"{expected_args} positional argument(s)",
        bundle_path=bundle_path,
        path="strategy.py",
        line=node.lineno,
        column=node.col_offset + 1,
    )


def is_forbidden_runtime_import(module: str) -> bool:
    if module == "liang.strategy" or module.startswith("liang.strategy."):
        return False
    if module == "liang" or module.startswith("liang."):
        return True
    return any(module == prefix or module.startswith(f"{prefix}.") for prefix in _FORBIDDEN_IMPORT_PREFIXES)


def _function_contains_yield(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> bool:
    pending = list(node.body)
    while pending:
        current = pending.pop()
        if isinstance(current, (ast.Yield, ast.YieldFrom)):
            return True
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        pending.extend(ast.iter_child_nodes(current))
    return False


def _non_function_bindings(tree: ast.Module) -> dict[str, ast.AST]:
    bindings: dict[str, ast.AST] = {}
    for statement in tree.body:
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if isinstance(statement, ast.ClassDef):
            bindings[statement.name] = statement
            continue
        for node in ast.walk(statement):
            if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                bindings[node.id] = node
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    bindings[alias.asname or alias.name.split(".", 1)[0]] = node
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    bindings[alias.asname or alias.name] = node
    return bindings


def _dependency_diagnostic(
    module: str,
    *,
    bundle_path: str,
    path: str,
    node: ast.AST,
) -> BundleDiagnostic | None:
    if not module or module == "liang.strategy" or module.startswith("liang.strategy."):
        return None
    root = module.split(".", 1)[0]
    try:
        available = importlib.util.find_spec(root) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        available = False
    if available:
        return None
    return error(
        "DEPENDENCY_UNAVAILABLE",
        f"installed Python dependency is unavailable: {root}",
        bundle_path=bundle_path,
        path=path,
        line=getattr(node, "lineno", None),
        column=(getattr(node, "col_offset", 0) + 1),
        details={"module": module, "package": root},
    )


def _validate_python(
    path: str,
    raw: bytes,
    *,
    bundle_path: str,
    entrypoint: bool,
) -> tuple[ast.Module | None, tuple[BundleDiagnostic, ...]]:
    diagnostics: list[BundleDiagnostic] = []
    try:
        source = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        return None, (
            error(
                "INVALID_UTF8",
                f"Python source must be UTF-8: {exc}",
                bundle_path=bundle_path,
                path=path,
            ),
        )
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError as exc:
        return None, (
            error(
                "PYTHON_SYNTAX_ERROR",
                exc.msg,
                bundle_path=bundle_path,
                path=path,
                line=exc.lineno,
                column=exc.offset,
            ),
        )

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if is_forbidden_runtime_import(alias.name):
                    diagnostics.append(
                        error(
                            "FORBIDDEN_IMPORT",
                            f"forbidden import: {alias.name}",
                            bundle_path=bundle_path,
                            path=path,
                            line=node.lineno,
                            column=node.col_offset + 1,
                        )
                    )
                else:
                    dependency = _dependency_diagnostic(
                        alias.name,
                        bundle_path=bundle_path,
                        path=path,
                        node=node,
                    )
                    if dependency is not None:
                        diagnostics.append(dependency)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level > 1 or (
                node.level == 1 and module != "lib" and not module.startswith("lib.")
            ):
                diagnostics.append(
                    error(
                        "FORBIDDEN_IMPORT",
                        "relative imports must remain under .lib",
                        bundle_path=bundle_path,
                        path=path,
                        line=node.lineno,
                        column=node.col_offset + 1,
                    )
                )
            elif node.level == 0 and is_forbidden_runtime_import(module):
                diagnostics.append(
                    error(
                        "FORBIDDEN_IMPORT",
                        f"forbidden import: {module}",
                        bundle_path=bundle_path,
                        path=path,
                        line=node.lineno,
                        column=node.col_offset + 1,
                    )
                )
            elif node.level == 0:
                dependency = _dependency_diagnostic(
                    module,
                    bundle_path=bundle_path,
                    path=path,
                    node=node,
                )
                if dependency is not None:
                    diagnostics.append(dependency)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in _FORBIDDEN_CALL_NAMES:
                diagnostics.append(
                    error(
                        "FORBIDDEN_RUNTIME_CAPABILITY",
                        f"forbidden runtime capability: {node.func.id}",
                        bundle_path=bundle_path,
                        path=path,
                        line=node.lineno,
                        column=node.col_offset + 1,
                    )
                )

    if entrypoint:
        functions: dict[str, list[ast.FunctionDef | ast.AsyncFunctionDef]] = {}
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions.setdefault(node.name, []).append(node)
        for name, count in (("initialize", 1), ("on_bar", 1)):
            nodes = functions.get(name, [])
            if len(nodes) != 1:
                diagnostics.append(
                    error(
                        "ENTRYPOINT_MISSING",
                        f"strategy.py must export exactly one {name}(ctx)",
                        bundle_path=bundle_path,
                        path=path,
                    )
                )
            else:
                signature_error = _validate_signature(
                    nodes[0], count, bundle_path=bundle_path
                )
                if signature_error is not None:
                    diagnostics.append(signature_error)
        for name in ("on_order_update", "on_fill"):
            nodes = functions.get(name, [])
            if len(nodes) > 1:
                diagnostics.append(
                    error(
                        "INVALID_ENTRYPOINT_SIGNATURE",
                        f"strategy.py exports {name} more than once",
                        bundle_path=bundle_path,
                        path=path,
                    )
                )
            elif nodes:
                signature_error = _validate_signature(
                    nodes[0], 2, bundle_path=bundle_path
                )
                if signature_error is not None:
                    diagnostics.append(signature_error)
        rebound = _non_function_bindings(tree)
        for name in ("initialize", "on_bar", "on_order_update", "on_fill"):
            node = rebound.get(name)
            if node is not None:
                diagnostics.append(
                    error(
                        "ENTRYPOINT_REBOUND",
                        f"strategy.py entrypoint {name} cannot be rebound",
                        bundle_path=bundle_path,
                        path=path,
                        line=getattr(node, "lineno", None),
                        column=getattr(node, "col_offset", 0) + 1,
                    )
                )
        if functions.get("prepare"):
            node = functions["prepare"][0]
            diagnostics.append(
                error(
                    "FORBIDDEN_RUNTIME_CAPABILITY",
                    "ctx-v1 does not expose prepare(all_bars)",
                    bundle_path=bundle_path,
                    path=path,
                    line=node.lineno,
                    column=node.col_offset + 1,
                )
            )
    return tree, tuple(diagnostics)


def validate_runtime_files(
    files: Mapping[str, bytes], *, bundle_path: str
) -> RuntimeValidation:
    diagnostics: list[BundleDiagnostic] = []
    manifest: StrategyManifest | None = None
    raw_manifest = files.get("strategy.toml")
    if raw_manifest is None:
        diagnostics.append(
            error(
                "MANIFEST_MISSING",
                "required Bundle file is missing: strategy.toml",
                bundle_path=bundle_path,
                path="strategy.toml",
            )
        )
    else:
        try:
            manifest = parse_strategy_manifest(raw_manifest, bundle_path=bundle_path)
        except BundleValidationError as exc:
            diagnostics.extend(exc.diagnostics)

    if "strategy.py" not in files:
        diagnostics.append(
            error(
                "ENTRYPOINT_MISSING",
                "required Bundle file is missing: strategy.py",
                bundle_path=bundle_path,
                path="strategy.py",
            )
        )
    for path, raw in files.items():
        if path == "strategy.toml":
            continue
        _tree, source_diagnostics = _validate_python(
            path,
            raw,
            bundle_path=bundle_path,
            entrypoint=path == "strategy.py",
        )
        diagnostics.extend(source_diagnostics)
    return RuntimeValidation(manifest=manifest, diagnostics=tuple(diagnostics))
