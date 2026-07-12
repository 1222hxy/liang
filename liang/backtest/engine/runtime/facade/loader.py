"""Load a script-style strategy ``.py`` file into a runnable strategy.

The file text is compiled and ``exec``-ed into a namespace carrying only the
façade API (``api.build_namespace``) plus a curated ``__builtins__``. Imports are
restricted to a safe compute allow-list: **the hard red line is that a strategy
file cannot import the Binance SDK / network / OS modules** and reach a live
venue. This is a guard-rail, not a security sandbox — Liang is a single-user
local desktop tool where running local ``.py`` is expected; the restriction
exists to keep strategies talking only to ``ctx`` and to prevent accidental
live-SDK use.
"""

from __future__ import annotations

import builtins as _builtins
from typing import Any

from .api import FacadeRuntime, build_namespace
from .strategy import ScriptStrategy

# Compute-only modules a strategy may import. Everything else (binance, ccxt,
# requests, urllib, http, socket, os, sys, subprocess, the project packages, ...)
# is denied so a strategy can never reach a live venue or the filesystem.
_ALLOWED_IMPORTS = frozenset({
    "math", "statistics", "datetime", "random", "collections", "itertools",
    "functools", "operator", "decimal", "fractions", "numbers", "numpy",
})
_ALLOWED_PROJECT_IMPORTS = frozenset({
    "liang.backtest.engine.cross_section",
    "liang.backtest.engine.indicators",
})

_SAFE_BUILTINS = (
    "abs", "all", "any", "bool", "bytes", "callable", "chr", "classmethod",
    "complex", "dict", "divmod", "enumerate", "filter", "float", "format",
    "frozenset", "hash", "hex", "int", "isinstance",
    "issubclass", "iter", "len", "list", "map", "max", "min", "next",
    "oct", "ord", "pow", "print", "property", "range", "repr", "reversed",
    "round", "set", "slice", "sorted", "staticmethod", "str", "sum",
    "super", "tuple", "zip",
    # exceptions a strategy might legitimately raise/catch
    "Exception", "ValueError", "TypeError", "KeyError", "IndexError",
    "RuntimeError", "ZeroDivisionError", "ArithmeticError", "StopIteration",
    "AttributeError", "NotImplementedError",
)


def _guarded_import(name: str, *args: Any, **kwargs: Any) -> Any:
    root = name.split(".")[0]
    if root in _ALLOWED_IMPORTS:
        return __import__(name, *args, **kwargs)
    fromlist = args[2] if len(args) >= 3 else kwargs.get("fromlist", ())
    if name in _ALLOWED_PROJECT_IMPORTS and fromlist:
        return __import__(name, *args, **kwargs)
    raise ImportError(f"importing {name!r} is not allowed in strategy files")


def _safe_builtins() -> dict[str, Any]:
    ns = {n: getattr(_builtins, n) for n in _SAFE_BUILTINS if hasattr(_builtins, n)}
    ns["__import__"] = _guarded_import
    ns["__build_class__"] = _builtins.__build_class__  # allow user helper classes
    return ns


def load_script_strategy(*, source: str, filename: str = "<strategy>",
                         params: dict[str, Any] | None = None,
                         trusted: bool = False) -> ScriptStrategy:
    """Compile a script-style strategy file and return a runnable ``ScriptStrategy``."""
    runtime = FacadeRuntime(params)
    ns = build_namespace(runtime)
    ns["__builtins__"] = _builtins.__dict__ if trusted else _safe_builtins()
    ns["__name__"] = "script_strategy"

    code = compile(source, filename, "exec")
    exec(code, ns)  # noqa: S102 - guarded namespace; single-user local tool

    initialize = ns.get("initialize")
    handle_data = ns.get("handle_data")
    if not callable(initialize):
        raise ValueError("strategy file must define initialize(context)")
    if not callable(handle_data):
        raise ValueError("strategy file must define handle_data(context, data)")

    return ScriptStrategy(
        runtime=runtime,
        initialize=initialize,
        handle_data=handle_data,
        before_trading_start=ns.get("before_trading_start"),
        after_trading_end=ns.get("after_trading_end"),
        params=params,
        filename=filename,
    )
