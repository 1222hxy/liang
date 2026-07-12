"""Errors raised by the pure risk kernel before runtime integration."""


class RiskKernelInputError(ValueError):
    """The supplied policy and snapshot cannot be evaluated unambiguously."""


class RiskLedgerError(ValueError):
    """A reservation or ledger transition violates the frozen risk contract."""


class RiskBudgetExceeded(RiskLedgerError):
    """An atomic reservation would exceed at least one dynamic budget."""


class RiskLedgerConflict(RiskLedgerError):
    """An idempotency key, sequence, or immutable ledger fact conflicts."""


__all__ = [
    "RiskBudgetExceeded",
    "RiskKernelInputError",
    "RiskLedgerConflict",
    "RiskLedgerError",
]
