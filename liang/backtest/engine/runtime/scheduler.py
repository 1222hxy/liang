"""Deterministic UTC scheduler shared by every ``RuntimeContext`` backend."""

from __future__ import annotations

import calendar
import datetime as dt
from dataclasses import dataclass
from typing import Any, Callable, Literal


ScheduleKind = Literal["daily", "weekly", "monthly", "every_bar"]
MisfirePolicy = Literal["skip", "fire_once"]


@dataclass(slots=True)
class _ScheduleEntry:
    kind: ScheduleKind
    callback: Callable[[Any], None]
    hour: int = 0
    minute: int = 0
    day: int = 1
    misfire: MisfirePolicy | None = None
    last_occurrence: int | None = None


class RuntimeScheduler:
    """Run registered callbacks when bar-open time crosses UTC occurrences."""

    def __init__(self) -> None:
        self._entries: list[_ScheduleEntry] = []

    def run_daily(
        self,
        callback: Callable[[Any], None],
        time: str = "every_bar",
        *,
        misfire: MisfirePolicy | None = None,
    ) -> None:
        self._validate_callback(callback)
        policy = _normalize_misfire(misfire)
        if str(time).lower() == "every_bar":
            self._entries.append(
                _ScheduleEntry("every_bar", callback, misfire=policy)
            )
            return
        hour, minute = parse_utc_time(time)
        self._entries.append(
            _ScheduleEntry("daily", callback, hour, minute, misfire=policy)
        )

    def run_weekly(
        self,
        callback: Callable[[Any], None],
        weekday: int = 1,
        time: str = "00:00",
        *,
        misfire: MisfirePolicy | None = None,
    ) -> None:
        self._validate_callback(callback)
        policy = _normalize_misfire(misfire)
        if not isinstance(weekday, int) or not 1 <= weekday <= 7:
            raise ValueError("run_weekly weekday must be an integer from 1 (Monday) to 7")
        hour, minute = parse_utc_time(time)
        self._entries.append(
            _ScheduleEntry("weekly", callback, hour, minute, weekday, policy)
        )

    def run_monthly(
        self,
        callback: Callable[[Any], None],
        monthday: int = 1,
        time: str = "00:00",
        *,
        misfire: MisfirePolicy | None = None,
    ) -> None:
        self._validate_callback(callback)
        policy = _normalize_misfire(misfire)
        if not isinstance(monthday, int) or not 1 <= monthday <= 31:
            raise ValueError("run_monthly monthday must be an integer from 1 to 31")
        hour, minute = parse_utc_time(time)
        self._entries.append(
            _ScheduleEntry("monthly", callback, hour, minute, monthday, policy)
        )

    def advance(self, previous_open: int | None, current_open: int, ctx: Any) -> None:
        """Dispatch every occurrence in ``previous_open < due <= current_open``."""
        current = int(current_open)
        if previous_open is None:
            current_dt = _utc(current)
            previous = int(
                current_dt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            ) - 1
        else:
            previous = int(previous_open)
        if current < previous:
            raise ValueError("scheduler time cannot move backwards")

        due: list[tuple[int, int, _ScheduleEntry]] = []
        completed: list[tuple[_ScheduleEntry, int]] = []
        for index, entry in enumerate(self._entries):
            if entry.kind == "every_bar":
                due.append((current, index, entry))
                completed.append((entry, current))
                continue
            occurrences = [
                occurrence
                for occurrence in _occurrences(entry, previous, current)
                if (
                    entry.last_occurrence is None
                    or occurrence > entry.last_occurrence
                )
            ]
            if not occurrences:
                continue
            completed.append((entry, occurrences[-1]))
            if entry.misfire is None:
                due.extend((occurrence, index, entry) for occurrence in occurrences)
                continue

            missed = [occurrence for occurrence in occurrences if occurrence < current]
            on_time = [occurrence for occurrence in occurrences if occurrence == current]
            if missed:
                _record_misfire(
                    ctx,
                    entry,
                    current=current,
                    missed=missed,
                    coalesced_with_current=bool(on_time),
                )
            if on_time:
                due.append((current, index, entry))
            elif missed and entry.misfire == "fire_once":
                due.append((missed[-1], index, entry))

        for occurrence, _index, entry in sorted(due, key=lambda item: (item[0], item[1])):
            entry.callback(ctx)
        for entry, occurrence in completed:
            entry.last_occurrence = occurrence

    @property
    def registration_count(self) -> int:
        return len(self._entries)

    def snapshot(self) -> dict[str, Any]:
        """Serialize registration specs and occurrence cursors, never callbacks."""
        return {
            "version": 1,
            "entries": [
                {
                    "kind": entry.kind,
                    "hour": entry.hour,
                    "minute": entry.minute,
                    "day": entry.day,
                    "misfire": entry.misfire,
                    "lastOccurrence": entry.last_occurrence,
                }
                for entry in self._entries
            ],
        }

    def restore(self, snapshot: dict[str, Any]) -> None:
        """Restore cursors after the strategy re-registers equivalent callbacks."""
        if not isinstance(snapshot, dict) or snapshot.get("version") != 1:
            raise ValueError("unsupported scheduler checkpoint version")
        rows = snapshot.get("entries")
        if not isinstance(rows, list) or len(rows) != len(self._entries):
            raise ValueError(
                "scheduler checkpoint registrations do not match initialized strategy"
            )
        for entry, row in zip(self._entries, rows):
            if not isinstance(row, dict) or _entry_spec(entry) != {
                "kind": row.get("kind"),
                "hour": row.get("hour"),
                "minute": row.get("minute"),
                "day": row.get("day"),
                "misfire": row.get("misfire"),
            }:
                raise ValueError(
                    "scheduler checkpoint registrations do not match initialized strategy"
                )
            occurrence = row.get("lastOccurrence")
            if occurrence is not None and not isinstance(occurrence, int):
                raise ValueError("scheduler checkpoint occurrence must be an integer")
            entry.last_occurrence = occurrence

    @staticmethod
    def _validate_callback(callback: Callable[[Any], None]) -> None:
        if not callable(callback):
            raise TypeError("scheduler callback must be callable")


def parse_utc_time(value: Any) -> tuple[int, int]:
    if not isinstance(value, str):
        raise ValueError("schedule time must be strict UTC 'HH:MM'")
    parts = value.strip().split(":")
    if len(parts) != 2 or any(len(part) != 2 or not part.isdigit() for part in parts):
        raise ValueError(f"invalid schedule time {value!r}; expected strict UTC 'HH:MM'")
    hour, minute = (int(part) for part in parts)
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValueError(f"invalid schedule time {value!r}; expected strict UTC 'HH:MM'")
    return hour, minute


def _normalize_misfire(value: Any) -> MisfirePolicy | None:
    if value is None:
        return None
    normalized = str(value).strip().lower()
    if normalized not in {"skip", "fire_once"}:
        raise ValueError("misfire must be 'skip' or 'fire_once'")
    return normalized  # type: ignore[return-value]


def _entry_spec(entry: _ScheduleEntry) -> dict[str, Any]:
    return {
        "kind": entry.kind,
        "hour": entry.hour,
        "minute": entry.minute,
        "day": entry.day,
        "misfire": entry.misfire,
    }


def _record_misfire(
    ctx: Any,
    entry: _ScheduleEntry,
    *,
    current: int,
    missed: list[int],
    coalesced_with_current: bool,
) -> None:
    events = getattr(ctx, "runtime_events", None)
    if not isinstance(events, list):
        return
    if entry.misfire == "skip":
        action = "skipped"
    elif coalesced_with_current:
        action = "coalesced-with-current"
    else:
        action = "fired-once"
    events.append({
        "eventType": "MISFIRE",
        "time": int(current),
        "scheduleKind": entry.kind,
        "policy": entry.misfire,
        "action": action,
        "missedCount": len(missed),
        "firstScheduledTime": missed[0],
        "lastScheduledTime": missed[-1],
    })


def _occurrences(entry: _ScheduleEntry, previous: int, current: int) -> list[int]:
    start_date = _utc(previous).date()
    end_date = _utc(current).date()
    occurrences: list[int] = []
    date = start_date
    while date <= end_date:
        if _date_matches(entry, date):
            occurrence = int(
                dt.datetime(
                    date.year,
                    date.month,
                    date.day,
                    entry.hour,
                    entry.minute,
                    tzinfo=dt.timezone.utc,
                ).timestamp()
            )
            if previous < occurrence <= current:
                occurrences.append(occurrence)
        date += dt.timedelta(days=1)
    return occurrences


def _date_matches(entry: _ScheduleEntry, date: dt.date) -> bool:
    if entry.kind == "daily":
        return True
    if entry.kind == "weekly":
        return date.isoweekday() == entry.day
    if entry.kind == "monthly":
        last_day = calendar.monthrange(date.year, date.month)[1]
        return date.day == min(entry.day, last_day)
    return False


def _utc(timestamp: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(int(timestamp), dt.timezone.utc)


__all__ = ["MisfirePolicy", "RuntimeScheduler", "parse_utc_time"]
