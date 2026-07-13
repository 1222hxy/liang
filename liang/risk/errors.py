"""Errors raised by the pure risk kernel before runtime integration."""


class RiskKernelInputError(ValueError):
    """The supplied policy and snapshot cannot be evaluated unambiguously."""


class RiskLedgerError(ValueError):
    """A reservation or ledger transition violates the frozen risk contract."""


class RiskBudgetExceeded(RiskLedgerError):
    """An atomic reservation would exceed at least one dynamic budget."""


class RiskLedgerConflict(RiskLedgerError):
    """An idempotency key, sequence, or immutable ledger fact conflicts."""


class RiskGateInputError(ValueError):
    """A Gate request cannot be evaluated from its supplied frozen facts."""


class RiskStrategyInputError(ValueError):
    """A staged strategy-risk session received an invalid public input."""


__all__ = [
    "RiskBudgetExceeded",
    "RiskGateInputError",
    "RiskKernelInputError",
    "RiskLedgerConflict",
    "RiskLedgerError",
    "RiskStrategyInputError",
]
