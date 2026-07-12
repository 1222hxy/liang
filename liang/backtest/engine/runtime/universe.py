"""Static candidate pool with a dynamically active trading subset."""

from __future__ import annotations

from collections.abc import Callable, MutableMapping, Sequence
from typing import Any


ACTIVE_UNIVERSE_STATE_KEY = "active_universe"


class RuntimeUniverse:
    """Candidate symbols are preloaded; only the active subset may open risk.

    The object is intentionally small and backend-agnostic.  Market data stays
    available for every candidate.  A backend callback receives active-set
    changes and is responsible for enforcing them at its order-risk boundary.
    """

    def __init__(
        self,
        candidate_symbols: Sequence[str],
        *,
        state: MutableMapping[str, Any],
        events: list[dict[str, Any]],
        now: Callable[[], int],
        apply_active: Callable[[tuple[str, ...]], bool],
    ) -> None:
        self._state = state
        self._events = events
        self._now = now
        self._apply_active = apply_active
        self._data_candidates = _normalize_symbols(candidate_symbols)
        self._candidates = self._data_candidates
        if not self._data_candidates:
            raise ValueError("runtime universe candidate pool must not be empty")

        restored = state.get(ACTIVE_UNIVERSE_STATE_KEY)
        if restored is None:
            self._active = self._candidates
            self._restored = False
        else:
            self._active = self._validated_active(restored)
            self._restored = True
            self._state[ACTIVE_UNIVERSE_STATE_KEY] = list(self._active)
        self._apply_active(self._active)

    @property
    def candidates(self) -> tuple[str, ...]:
        return self._candidates

    @property
    def active_symbols(self) -> tuple[str, ...]:
        return self._active

    def is_active(self, symbol: str) -> bool:
        return _normalize_symbol(symbol) in self._active

    def _configure_candidates(self, symbols: Sequence[str]) -> None:
        """Narrow the preloaded data pool to a strategy's static declaration."""
        candidates = _normalize_symbols(symbols)
        if not candidates:
            raise ValueError("strategy universe candidate pool must not be empty")
        unknown = [symbol for symbol in candidates if symbol not in self._data_candidates]
        if unknown:
            raise ValueError(
                "strategy universe contains symbol(s) without preloaded data: "
                + ", ".join(unknown)
            )

        previous_candidates = self._candidates
        self._candidates = candidates
        try:
            if self._restored:
                active = self._validated_active(self._active)
            else:
                active = candidates
            self._apply_active(active)
        except Exception:
            self._candidates = previous_candidates
            raise
        self._active = active

    def set_active(self, symbols: str | Sequence[str]) -> tuple[str, ...]:
        requested = [symbols] if isinstance(symbols, str) else list(symbols)
        active = self._validated_active(requested)
        previous = self._active
        if active == previous:
            self._state[ACTIVE_UNIVERSE_STATE_KEY] = list(active)
            return active

        supported = bool(self._apply_active(active))
        if not supported:
            raise NotImplementedError(
                "active universe changes are not supported by this order backend"
            )

        self._active = active
        self._restored = True
        self._state[ACTIVE_UNIVERSE_STATE_KEY] = list(active)
        self._events.append(
            {
                "eventType": "UNIVERSE",
                "time": int(self._now()),
                "candidateSymbols": list(self._candidates),
                "previousActiveSymbols": list(previous),
                "activeSymbols": list(active),
                "action": "set-active",
            }
        )
        return active

    def restore_from_state(self) -> tuple[str, ...]:
        """Reapply checkpoint state without emitting a synthetic change event."""
        restored = self._state.get(ACTIVE_UNIVERSE_STATE_KEY)
        if restored is None:
            active = self._candidates
            self._restored = False
        else:
            active = self._validated_active(restored)
            self._state[ACTIVE_UNIVERSE_STATE_KEY] = list(active)
            self._restored = True
        self._apply_active(active)
        self._active = active
        return active

    def _validated_active(self, symbols: Any) -> tuple[str, ...]:
        if isinstance(symbols, str):
            raw = [symbols]
        elif isinstance(symbols, Sequence):
            raw = list(symbols)
        else:
            raise TypeError("active universe must be a symbol or sequence of symbols")
        requested = set(_normalize_symbols(raw))
        unknown = sorted(requested - set(self._candidates))
        if unknown:
            raise ValueError(
                "active universe must stay inside the static candidate pool; unknown: "
                + ", ".join(unknown)
            )
        return tuple(
            symbol for symbol in self._candidates if symbol in requested
        )


def _normalize_symbols(symbols: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(_normalize_symbol(symbol) for symbol in symbols))


def _normalize_symbol(symbol: Any) -> str:
    normalized = str(symbol).strip().upper()
    if not normalized:
        raise ValueError("universe symbol cannot be empty")
    return normalized


__all__ = ["ACTIVE_UNIVERSE_STATE_KEY", "RuntimeUniverse"]
