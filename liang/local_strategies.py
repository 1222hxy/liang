"""Discover and freeze single-file strategies from the repository strategy root."""

from __future__ import annotations

import ast
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .backtest.analysis import declared_script_config, declared_script_universe


APP_ROOT = Path(__file__).resolve().parent.parent
STRATEGIES_ROOT = APP_ROOT / "strategies"


class LocalStrategyPathError(ValueError):
    """Raised when a client path is outside the supported strategy namespace."""


class LocalStrategyReadError(OSError):
    """Raised when a valid local strategy path cannot be read as UTF-8."""


def resolve_local_strategy_path(
    source_path: str,
    *,
    root: Path | None = None,
    require_exists: bool = True,
) -> Path:
    strategy_root = (root or STRATEGIES_ROOT).resolve()
    raw = str(source_path).strip()
    candidate = Path(raw)
    if not raw or candidate.is_absolute() or len(candidate.parts) != 1:
        raise LocalStrategyPathError("sourcePath must name one top-level .py file in strategies/")
    if candidate.suffix.lower() != ".py" or candidate.name in {".", ".."}:
        raise LocalStrategyPathError("sourcePath must name one top-level .py file in strategies/")

    resolved = (strategy_root / candidate).resolve()
    try:
        resolved.relative_to(strategy_root)
    except ValueError as exc:
        raise LocalStrategyPathError("sourcePath must stay inside strategies/") from exc
    if require_exists and (not resolved.exists() or not resolved.is_file()):
        raise FileNotFoundError(f"Local strategy file does not exist: {candidate.name}")
    return resolved


def read_local_strategy(
    source_path: str,
    *,
    root: Path | None = None,
) -> dict[str, Any]:
    path = resolve_local_strategy_path(source_path, root=root)
    try:
        raw = path.read_bytes()
        source = raw.decode("utf-8")
        stat = path.stat()
    except (OSError, UnicodeDecodeError) as exc:
        raise LocalStrategyReadError(f"Unable to read local strategy {path.name} as UTF-8: {exc}") from exc
    return {
        "path": path,
        "sourceCode": source,
        "sourceSha256": hashlib.sha256(raw).hexdigest(),
        "sourceMtime": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat().replace("+00:00", "Z"),
        "sizeBytes": stat.st_size,
    }


def _docstring_first_paragraph(tree: ast.Module) -> str:
    docstring = ast.get_docstring(tree, clean=True) or ""
    paragraphs = docstring.split("\n\n", 1)
    return " ".join(line.strip() for line in paragraphs[0].splitlines() if line.strip())


def inspect_local_strategy(path: Path) -> dict[str, Any]:
    strategy_id = path.stem
    base: dict[str, Any] = {
        "id": strategy_id,
        "name": path.name,
        "path": path.name,
        "modifiedAt": None,
        "sizeBytes": 0,
        "sourceSha256": "",
        "docstring": "",
        "declaredUniverse": [],
        "strategyConfig": {},
        "syntaxOk": False,
        "syntaxError": None,
    }
    try:
        frozen = read_local_strategy(path.name, root=path.parent)
        source = frozen["sourceCode"]
        base.update({
            "modifiedAt": frozen["sourceMtime"],
            "sizeBytes": frozen["sizeBytes"],
            "sourceSha256": frozen["sourceSha256"],
        })
        tree = ast.parse(source, filename=path.name)
        base.update({
            "docstring": _docstring_first_paragraph(tree),
            "declaredUniverse": declared_script_universe(source),
            "strategyConfig": declared_script_config(source),
            "syntaxOk": True,
        })
    except SyntaxError as exc:
        base["syntaxError"] = {
            "message": exc.msg,
            "line": exc.lineno,
            "column": exc.offset,
        }
    except (ValueError, TypeError) as exc:
        base["syntaxError"] = {"message": str(exc), "line": None, "column": None}
    except (OSError, UnicodeError, LocalStrategyPathError) as exc:
        base["syntaxError"] = {"message": str(exc), "line": None, "column": None}
    return base


def list_local_strategies(*, root: Path | None = None) -> list[dict[str, Any]]:
    strategy_root = root or STRATEGIES_ROOT
    strategy_root.mkdir(parents=True, exist_ok=True)
    return [
        inspect_local_strategy(path)
        for path in sorted(strategy_root.glob("*.py"), key=lambda item: item.name.lower())
        if path.is_file()
    ]
