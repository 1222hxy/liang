"""Archived HftBacktest feed conversion and inspection code."""

import json
from pathlib import Path
from typing import Any, Iterable


def require_hftbacktest():
    try:
        import hftbacktest
    except ImportError as exc:
        raise RuntimeError(
            "HftBacktest is not importable. Install dependencies with "
            ".\\.venv\\Scripts\\python.exe -m pip install -r requirements.txt. "
            "On Python 3.14/Windows, HftBacktest dependency resolution may require "
            "a compatible NumPy/Numba wheel set."
        ) from exc
    return hftbacktest


def convert_binance_jsonl_to_hft_npz(input_path: Path, output_path: Path) -> dict[str, int]:
    hftbacktest = require_hftbacktest()
    import numpy as np

    rows: list[tuple[int, int, int, float, float, int, int, float]] = []
    event_counts = {"depth": 0, "snapshot": 0, "trade": 0, "skipped": 0}

    for line in input_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            payload, local_ts = _parse_line(line)
        except (json.JSONDecodeError, ValueError):
            event_counts["skipped"] += 1
            continue

        message = payload.get("message", payload)
        if "data" in message:
            data = message["data"]
        else:
            data = message

        event_type = data.get("e")
        if event_type in {"depthUpdate", "depthSnapshot"}:
            is_snapshot = event_type == "depthSnapshot"
            flag = hftbacktest.DEPTH_SNAPSHOT_EVENT if is_snapshot else hftbacktest.DEPTH_EVENT
            exch_ts = _millis_to_nanos(int(data.get("T") or data.get("E") or 0))
            if exch_ts <= 0:
                event_counts["skipped"] += 1
                continue
            for price, quantity in data.get("b", []):
                rows.append(
                    _row(
                        hftbacktest.BUY_EVENT | flag | hftbacktest.EXCH_EVENT | hftbacktest.LOCAL_EVENT,
                        exch_ts,
                        local_ts,
                        price,
                        quantity,
                    )
                )
            for price, quantity in data.get("a", []):
                rows.append(
                    _row(
                        hftbacktest.SELL_EVENT | flag | hftbacktest.EXCH_EVENT | hftbacktest.LOCAL_EVENT,
                        exch_ts,
                        local_ts,
                        price,
                        quantity,
                    )
                )
            event_counts["snapshot" if is_snapshot else "depth"] += 1
        elif event_type == "trade":
            exch_ts = _millis_to_nanos(int(data.get("T") or data.get("E") or 0))
            if exch_ts <= 0:
                event_counts["skipped"] += 1
                continue
            side = hftbacktest.SELL_EVENT if data.get("m") else hftbacktest.BUY_EVENT
            rows.append(
                _row(
                    side | hftbacktest.TRADE_EVENT | hftbacktest.EXCH_EVENT | hftbacktest.LOCAL_EVENT,
                    exch_ts,
                    local_ts,
                    data.get("p"),
                    data.get("q"),
                )
            )
            event_counts["trade"] += 1
        else:
            event_counts["skipped"] += 1

    data = np.array(rows, dtype=hftbacktest.event_dtype)
    if len(data) > 0:
        data.sort(order=["local_ts", "exch_ts"])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(output_path, data=data)
    event_counts["rows"] = len(data)
    return event_counts


def summarize_hft_npz(path: Path) -> dict[str, Any]:
    require_hftbacktest()
    import numpy as np

    data = np.load(path)["data"]
    if len(data) == 0:
        return {"rows": 0}
    return {
        "rows": int(len(data)),
        "first_local_ts": int(data["local_ts"][0]),
        "last_local_ts": int(data["local_ts"][-1]),
        "min_price": float(data["px"].min()),
        "max_price": float(data["px"].max()),
        "total_quantity": float(data["qty"].sum()),
    }


def _parse_line(line: str) -> tuple[dict[str, Any], int]:
    stripped = line.strip()
    if stripped.startswith("{"):
        payload = json.loads(stripped)
        local_ts = int(payload.get("local_ts") or 0)
        if local_ts <= 0:
            local_ts = _millis_to_nanos(int(payload.get("E") or payload.get("data", {}).get("E") or 0))
        return payload, local_ts

    first, rest = stripped.split(maxsplit=1)
    return json.loads(rest), int(first)


def _row(
    event: int,
    exch_ts: int,
    local_ts: int,
    price: str | float,
    quantity: str | float,
) -> tuple[int, int, int, float, float, int, int, float]:
    if local_ts <= 0:
        local_ts = exch_ts
    if local_ts < exch_ts:
        local_ts = exch_ts
    return (event, exch_ts, local_ts, float(price), float(quantity), 0, 0, 0.0)


def _millis_to_nanos(value: int) -> int:
    return value * 1_000_000
