"""Stable diagnostics and exceptions for Strategy Bundle operations."""

from __future__ import annotations

from .contracts import BundleDiagnostic


def error(
    code: str,
    message: str,
    *,
    bundle_path: str = "",
    path: str = "",
    line: int | None = None,
    column: int | None = None,
    details: dict[str, object] | None = None,
) -> BundleDiagnostic:
    return BundleDiagnostic(
        code=code,
        severity="error",
        message=message,
        bundle_path=bundle_path,
        path=path,
        line=line,
        column=column,
        details=details or {},
    )


def warning(
    code: str,
    message: str,
    *,
    bundle_path: str = "",
    path: str = "",
) -> BundleDiagnostic:
    return BundleDiagnostic(
        code=code,
        severity="warning",
        message=message,
        bundle_path=bundle_path,
        path=path,
    )


class BundleError(Exception):
    """Base class for stable Bundle failures."""

    code = "BUNDLE_ERROR"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class BundleValidationError(BundleError):
    code = "BUNDLE_INVALID"

    def __init__(self, diagnostics: tuple[BundleDiagnostic, ...]) -> None:
        self.diagnostics = diagnostics
        first = next(
            (item.message for item in diagnostics if item.severity == "error"),
            "Strategy Bundle is invalid",
        )
        super().__init__(first)


class BundleChangedError(BundleError):
    code = "BUNDLE_CHANGED_DURING_FREEZE"


class BundleVersionMismatchError(BundleError):
    code = "BUNDLE_VERSION_MISMATCH"

    def __init__(self, expected: str, actual: str) -> None:
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"Strategy Bundle version changed: expected {expected}, captured {actual}"
        )
