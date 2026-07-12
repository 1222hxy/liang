"""Errors raised by the pure risk kernel before runtime integration."""


class RiskKernelInputError(ValueError):
    """The supplied policy and snapshot cannot be evaluated unambiguously."""


__all__ = ["RiskKernelInputError"]
