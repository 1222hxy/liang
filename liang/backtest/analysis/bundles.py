"""End-to-end Bar, L1, Validation, and HFT analysis bundle orchestrators."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import sys
from typing import Any, Callable, Iterable
import uuid

from .datasets import (
    _load_futures_risk_data,
    build_mock_price_bars,
    load_price_bars,
    read_klines_from_zip,
    read_standard_kline_csv,
)
from .presets import (
    STRATEGY_PRESETS,
    WarehouseDataUnavailableError,
    _analysis_universe,
    _multi_market_inputs,
    normalize_custom_strategy,
)
from .reports import (
    _build_l1_analysis_report,
    build_analysis_report,
    build_analysis_report_from_hft_records,
    build_validation_report,
    report_filename,
    report_index_item,
    write_analysis_report,
)
from .simulation import _load_script_source, _primary_bar_series


def _pkg():
    return sys.modules["liang.backtest.analysis"]


def generate_analysis_bundle(
    *,
    symbol: str,
    interval: str,
    start_date: str,
    end_date: str,
    initial_capital: float,
    reports_root: Path,
    data_root: Path,
    use_binance_data: bool = True,
    use_warehouse_data: bool = False,
    local_data_path: Path | None = None,
    strategies: list[str] | None = None,
    custom_strategies: list[dict[str, Any]] | None = None,
    universe: str | Iterable[str] | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    strict_warehouse: bool = False,
    report_metadata: dict[str, Any] | None = None,
    strategy_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # Custom (user-authored) strategies bypass the preset registry entirely.
    if custom_strategies:
        selected = [normalize_custom_strategy(raw) for raw in custom_strategies]
    else:
        selected = [preset for preset in STRATEGY_PRESETS
                    if strategies is None or preset["id"] in strategies]
    if strategy_overrides:
        selected = [deepcopy(item) for item in selected]
        for item in selected:
            item.setdefault("parameters", {}).update(strategy_overrides)
    symbols = _analysis_universe(symbol, universe, selected)
    requires_futures_data = any(
        str(
            item.get("market")
            or item.get("parameters", {}).get("market")
            or ""
        ).lower()
        == "futures"
        for item in selected
    )
    funding_data = None
    risk_data = None
    if local_data_path is not None:
        if len(symbols) > 1:
            raise ValueError("A single local K-line dataset supports one symbol per backtest.")
        if local_data_path.suffix.lower() == ".zip":
            bars = read_klines_from_zip(local_data_path, symbol=symbol, interval=interval)
        elif local_data_path.suffix.lower() == ".csv":
            bars = read_standard_kline_csv(local_data_path, symbol=symbol, interval=interval)
        else:
            raise ValueError("Local K-line replay supports .csv and .zip files only.")
        start_ts = int(datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
        end_ts = int(datetime.strptime(end_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()) + 86400
        bars = [item for item in bars if start_ts <= int(item["time"]) < end_ts]
        data_files = [local_data_path.as_posix()]
        mode = "local-kline"
        fallback_reason = None
    elif len(symbols) > 1 and (use_binance_data or use_warehouse_data):
        warehouse_error = None
        try:
            loaded = _pkg().load_multi_symbol_market_data(
                symbols,
                interval=interval,
                start=start_date,
                end=end_date,
                output_dir=data_root,
                include_funding=requires_futures_data,
                include_mark_prices=requires_futures_data,
                include_brackets=requires_futures_data,
                include_rules=requires_futures_data,
                use_warehouse=use_warehouse_data,
                warehouse_market="futures" if requires_futures_data else "spot",
            )
        except Exception as exc:
            if not use_warehouse_data:
                raise
            if strict_warehouse:
                if isinstance(exc, WarehouseDataUnavailableError):
                    raise
                raise WarehouseDataUnavailableError(
                    f"Warehouse load failed: {exc}",
                    getattr(exc, "missing_ranges", None),
                ) from exc
            warehouse_error = str(exc)
            loaded = _pkg().load_multi_symbol_market_data(
                symbols,
                interval=interval,
                start=start_date,
                end=end_date,
                output_dir=data_root,
                include_funding=requires_futures_data,
                include_mark_prices=requires_futures_data,
                include_brackets=requires_futures_data,
                include_rules=requires_futures_data,
            )
        bars, data_files, funding_data, risk_data = _multi_market_inputs(
            loaded, symbol
        )
        if not requires_futures_data:
            funding_data = None
            risk_data = None
        warehouse_fetched = any(item.get("warehouseFetched") for item in loaded.values())
        mode = (
            "warehouse-fetched" if warehouse_error is None and use_warehouse_data and warehouse_fetched
            else "warehouse" if warehouse_error is None and use_warehouse_data
            else "binance-download"
        )
        fallback_reason = (
            f"Warehouse load failed; used public archive fallback: {warehouse_error}"
            if warehouse_error else None
        )
    elif len(symbols) > 1:
        bars = {
            item: build_mock_price_bars(
                symbol=item,
                interval=interval,
                start_date=start_date,
                end_date=end_date,
            )
            for item in symbols
        }
        data_files = []
        mode = "mock"
        fallback_reason = None
    else:
        bars, data_files, mode, fallback_reason = load_price_bars(
            symbol=symbol,
            interval=interval,
            start_date=start_date,
            end_date=end_date,
            data_root=data_root,
            use_binance_data=use_binance_data,
            use_warehouse_data=use_warehouse_data,
            warehouse_market="futures" if requires_futures_data else "spot",
            strict_warehouse=strict_warehouse,
        )
    reports_root.mkdir(parents=True, exist_ok=True)
    if funding_data is None and mode in {"binance-download", "warehouse", "warehouse-fetched"} and requires_futures_data:
        primary_bars = _primary_bar_series(bars, symbol)
        funding_data = _pkg().fetch_funding_rates(
            symbol,
            int(primary_bars[0]["time"]) - 8 * 3600,
            int(primary_bars[-1]["time"]),
            output_dir=data_root / "funding",
        )
        risk_data = _load_futures_risk_data(
            symbol, interval, primary_bars, data_root
        )
    created: list[dict[str, Any]] = []
    for preset in selected:
        report = build_analysis_report(
            bars=bars,
            strategy=deepcopy(preset),
            symbol=symbol,
            interval=interval,
            initial_capital=initial_capital,
            data_files=data_files,
            source_mode=mode,
            fallback_reason=fallback_reason,
            funding_data=funding_data,
            risk_data=risk_data,
            on_progress=on_progress,
        )
        if report_metadata:
            metadata = dict(report_metadata)
            playground_metadata = metadata.pop("playground", None)
            metadata["dataOrigin"] = mode
            report.update({
                "draft": bool(metadata.get("draft", False)),
                "runKind": metadata.get("runKind", "formal"),
            })
            report.setdefault("meta", {}).update(metadata)
            if playground_metadata:
                report["configSnapshot"].setdefault("playground", {}).update(playground_metadata)
        path = reports_root / report_filename(report, unique_suffix=uuid.uuid4().hex[:8])
        write_analysis_report(path, report)
        created.append(report_index_item(path, report))
    return {
        "created": created,
        "mode": mode,
        "symbol": symbol,
        "interval": interval,
        "timeRange": {"start": start_date, "end": end_date},
        "fallbackReason": fallback_reason,
    }


def generate_l1_analysis_bundle(
    *,
    dataset_path: Path,
    symbol: str,
    strategy_snapshot: dict[str, Any],
    initial_capital: float,
    reports_root: Path,
    start_ns: int | None = None,
    end_ns: int | None = None,
    execution_snapshot: dict[str, Any] | None = None,
    cost_snapshot: dict[str, Any] | None = None,
    allow_incomplete_data: bool = False,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Replay one observed-L1 dataset and write the standard analysis report."""
    from ..engine.broker import CostModel, ExchangeRules
    from ..engine.runtime.liquidity import L1EngineConfig, InstrumentPrecision, run_l1_backtest
    from liang.marketdata.l1 import inventory_l1_datasets, load_l1_events, validate_l1_dataset

    dataset_root = _l1_root_from_dataset_path(Path(dataset_path))
    symbol = symbol.upper()
    validation = validate_l1_dataset(
        dataset_root,
        symbol=symbol,
        start_ns=start_ns,
        end_ns=end_ns,
    )
    if validation["status"] == "Error":
        raise ValueError(f"L1 dataset integrity validation failed: {validation['errors']}")
    if validation["gaps"] and not allow_incomplete_data:
        raise ValueError("L1 dataset contains collection gaps in the requested range")
    inventory = inventory_l1_datasets(dataset_root)
    dataset = next((item for item in inventory if item["symbol"] == symbol), None)
    if dataset is None:
        raise ValueError(f"No observed L1 dataset found for {symbol}")
    rules_payload = dataset.get("rules") or {}
    tick_size = float(rules_payload.get("tickSize") or 0.01)
    step_size = float(rules_payload.get("stepSize") or 0.00001)
    min_notional = float(rules_payload.get("minNotional") or 0.0)
    rules = ExchangeRules(tick_size=tick_size, step_size=step_size, min_notional=min_notional)

    strategy = _l1_strategy_snapshot(strategy_snapshot)
    params = strategy["parameters"]
    engine_strategy = _create_l1_strategy(strategy)
    cost_payload = cost_snapshot or {}
    cost = CostModel(
        maker_fee=float(cost_payload.get("makerFeeRate", params.get("makerFee", 0.0002))),
        taker_fee=float(cost_payload.get("takerFeeRate", params.get("takerFee", 0.0004))),
        slippage_model="percent",
        slippage_rate=0.0,
    )
    execution = execution_snapshot or {}
    config = L1EngineConfig(
        initial_capital=float(initial_capital),
        rules=rules,
        cost=cost,
        position_mode=str(execution.get("positionMode") or params.get("positionMode") or "one_way"),
        margin_mode="isolated",
        submit_latency_ms=float(execution.get("submitLatencyMs") or 0.0),
        cancel_latency_ms=float(execution.get("cancelLatencyMs") or 0.0),
        visible_queue_multiplier=float(execution.get("visibleQueueMultiplier") or 1.0),
    )
    events = load_l1_events(
        dataset_root,
        symbol=symbol,
        start_ns=start_ns,
        end_ns=end_ns,
        allow_incomplete_data=allow_incomplete_data,
    )
    if not events:
        raise ValueError("L1 replay range does not contain executable market events")
    runtime = run_l1_backtest(
        events,
        engine_strategy,
        config,
        symbol=symbol,
        on_progress=on_progress,
    )
    precision = InstrumentPrecision.from_values(tick_size, step_size)
    report = _build_l1_analysis_report(
        events=events,
        runtime=runtime,
        precision=precision,
        strategy=strategy,
        dataset=dataset,
        validation=validation,
        initial_capital=initial_capital,
        execution=execution,
        cost=cost,
    )
    reports_root.mkdir(parents=True, exist_ok=True)
    path = reports_root / report_filename(report, unique_suffix=uuid.uuid4().hex[:8])
    write_analysis_report(path, report)
    return {
        "created": [report_index_item(path, report)],
        "mode": "l1-observed-replay",
        "symbol": symbol,
        "interval": "tick",
        "timeRange": {
            "start": report["source"]["timeRange"]["start"],
            "end": report["source"]["timeRange"]["end"],
        },
        "fallbackReason": None,
    }


def _l1_root_from_dataset_path(path: Path) -> Path:
    path = path.resolve()
    if path.name.startswith("symbol="):
        return path.parents[2]
    if (path / "venue=binance" / "market=usdm_futures").exists():
        return path
    raise ValueError("L1 dataset path must be a data/l1 root or symbol partition")


def _l1_strategy_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    params = dict(snapshot.get("params") or {})
    if snapshot.get("interface") == "ctx-v1" and snapshot.get("bundleSnapshot"):
        return normalize_custom_strategy(
            {
                "id": snapshot.get("strategyId"),
                "name": snapshot.get("strategyName"),
                "description": snapshot.get("description"),
                "interface": "ctx-v1",
                "market": snapshot.get("market") or "futures",
                "parameters": snapshot.get("engineParams") or {},
                "ctxParams": params,
                "bundleSnapshot": snapshot.get("bundleSnapshot"),
            }
        )
    source = params.get("sourceCode") or snapshot.get("sourceCode")
    if source:
        return normalize_custom_strategy({
            "id": snapshot.get("strategyId") or "script-strategy",
            "name": snapshot.get("strategyName") or "L1 script strategy",
            "description": snapshot.get("description") or "User script replayed on observed L1 events.",
            "sourceCode": source,
            "parameters": params,
            "interface": "script",
            "market": "futures",
        })
    strategy_id = str(snapshot.get("strategyId") or "runtime-ema-cross")
    preset = next((item for item in STRATEGY_PRESETS if item["id"] == strategy_id), None)
    if preset is None:
        raise ValueError(f"Unknown strategyId: {strategy_id}")
    strategy = deepcopy(preset)
    strategy["parameters"].update(params)
    return strategy


def _create_l1_strategy(strategy: dict[str, Any]) -> Any:
    interface = strategy.get("interface") or strategy.get("parameters", {}).get("interface")
    if interface == "runtime":
        from ..engine.strategy import create_strategy

        return create_strategy(strategy["id"], strategy["parameters"])
    if interface == "script":
        from ..engine.runtime.facade import load_script_strategy

        source, filename = _load_script_source(strategy, strategy["parameters"])
        params = strategy["parameters"]
        return load_script_strategy(
            source=source,
            filename=filename,
            params=params,
            trusted=params.get("sourceKind") == "local",
        )
    if interface == "ctx-v1":
        from ...strategy_bundles import load_bundle_strategy

        return load_bundle_strategy(
            bundle_snapshot=strategy["bundleSnapshot"],
            params=strategy.get("ctxParams") or {},
            strategy_id=strategy["id"],
            strategy_name=strategy["name"],
            market=strategy.get("market") or "futures",
        )
    raise ValueError(
        "L1 observed replay requires a runtime or script strategy with on_bar/on_market_event"
    )


def generate_validation_bundle(
    *,
    symbol: str,
    interval: str,
    start_date: str,
    end_date: str,
    initial_capital: float,
    reports_root: Path,
    data_root: Path,
    use_binance_data: bool = True,
    use_warehouse_data: bool = False,
    local_data_path: Path | None = None,
    strategies: list[str] | None = None,
    custom_strategies: list[dict[str, Any]] | None = None,
    universe: str | Iterable[str] | None = None,
    validation_config: dict[str, Any] | None = None,
    on_progress: Callable[[str, int], None] | None = None,
    strategy_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if custom_strategies:
        selected = [normalize_custom_strategy(raw) for raw in custom_strategies]
    else:
        selected = [preset for preset in STRATEGY_PRESETS
                    if strategies is None or preset["id"] in strategies]
    if strategy_overrides:
        selected = [deepcopy(item) for item in selected]
        for item in selected:
            item.setdefault("parameters", {}).update(strategy_overrides)
    symbols = _analysis_universe(symbol, universe, selected)
    requires_futures_data = any(
        str(
            item.get("market")
            or item.get("parameters", {}).get("market")
            or ""
        ).lower()
        == "futures"
        for item in selected
    )
    funding_data = None
    risk_data = None
    if local_data_path is not None:
        if len(symbols) > 1:
            raise ValueError("A single local K-line dataset supports one symbol per validation.")
        if local_data_path.suffix.lower() == ".zip":
            bars = read_klines_from_zip(local_data_path, symbol=symbol, interval=interval)
        elif local_data_path.suffix.lower() == ".csv":
            bars = read_standard_kline_csv(local_data_path, symbol=symbol, interval=interval)
        else:
            raise ValueError("Local K-line replay supports .csv and .zip files only.")
        start_ts = int(datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
        end_ts = int(datetime.strptime(end_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()) + 86400
        bars = [item for item in bars if start_ts <= int(item["time"]) < end_ts]
        data_files = [local_data_path.as_posix()]
        mode = "local-kline"
        fallback_reason = None
    elif len(symbols) > 1 and (use_binance_data or use_warehouse_data):
        warehouse_error = None
        try:
            loaded = _pkg().load_multi_symbol_market_data(
                symbols,
                interval=interval,
                start=start_date,
                end=end_date,
                output_dir=data_root,
                include_funding=requires_futures_data,
                include_mark_prices=requires_futures_data,
                include_brackets=requires_futures_data,
                include_rules=requires_futures_data,
                use_warehouse=use_warehouse_data,
                warehouse_market="futures" if requires_futures_data else "spot",
            )
        except Exception as exc:
            if not use_warehouse_data:
                raise
            warehouse_error = str(exc)
            loaded = _pkg().load_multi_symbol_market_data(
                symbols,
                interval=interval,
                start=start_date,
                end=end_date,
                output_dir=data_root,
                include_funding=requires_futures_data,
                include_mark_prices=requires_futures_data,
                include_brackets=requires_futures_data,
                include_rules=requires_futures_data,
            )
        bars, data_files, funding_data, risk_data = _multi_market_inputs(
            loaded, symbol
        )
        if not requires_futures_data:
            funding_data = None
            risk_data = None
        mode = "warehouse" if warehouse_error is None and use_warehouse_data else "binance-download"
        fallback_reason = (
            f"Warehouse load failed; used public archive fallback: {warehouse_error}"
            if warehouse_error else None
        )
    elif len(symbols) > 1:
        bars = {
            item: build_mock_price_bars(
                symbol=item,
                interval=interval,
                start_date=start_date,
                end_date=end_date,
            )
            for item in symbols
        }
        data_files = []
        mode = "mock"
        fallback_reason = None
    else:
        bars, data_files, mode, fallback_reason = load_price_bars(
            symbol=symbol,
            interval=interval,
            start_date=start_date,
            end_date=end_date,
            data_root=data_root,
            use_binance_data=use_binance_data,
            use_warehouse_data=use_warehouse_data,
            warehouse_market="futures" if requires_futures_data else "spot",
        )
    reports_root.mkdir(parents=True, exist_ok=True)
    if funding_data is None and mode in {"binance-download", "warehouse", "warehouse-fetched"} and requires_futures_data:
        primary_bars = _primary_bar_series(bars, symbol)
        funding_data = _pkg().fetch_funding_rates(
            symbol,
            int(primary_bars[0]["time"]) - 8 * 3600,
            int(primary_bars[-1]["time"]),
            output_dir=data_root / "funding",
        )
        risk_data = _load_futures_risk_data(
            symbol, interval, primary_bars, data_root
        )
    created: list[dict[str, Any]] = []
    for preset in selected:
        report = build_validation_report(
            bars=bars,
            strategy=deepcopy(preset),
            symbol=symbol,
            interval=interval,
            initial_capital=initial_capital,
            data_files=data_files,
            source_mode=mode,
            fallback_reason=fallback_reason,
            funding_data=funding_data,
            risk_data=risk_data,
            validation_config=validation_config,
            on_validation_progress=on_progress,
        )
        path = reports_root / report_filename(report, unique_suffix=uuid.uuid4().hex[:8])
        write_analysis_report(path, report)
        created.append(report_index_item(path, report))
    return {
        "created": created,
        "mode": mode,
        "symbol": symbol,
        "interval": interval,
        "timeRange": {"start": start_date, "end": end_date},
        "fallbackReason": fallback_reason,
    }


def generate_hft_backtest_analysis(
    *,
    data_path: Path,
    reports_root: Path,
    raw_output_path: Path,
    symbol: str,
    interval: str,
    strategy_id: str,
    initial_capital: float,
    tick_size: float,
    lot_size: float,
    maker_fee: float,
    taker_fee: float,
    order_qty: float,
    interval_ns: int,
    max_steps: int,
) -> dict[str, Any]:
    from ..microstructure.hftbacktest.runner import (
        run_aggressive_replay_strategy,
        run_tiny_maker_strategy,
    )
    import numpy as np

    if strategy_id == "tiny-maker":
        run_tiny_maker_strategy(
            data_path=data_path,
            output_path=raw_output_path,
            tick_size=tick_size,
            lot_size=lot_size,
            maker_fee=maker_fee,
            taker_fee=taker_fee,
            order_qty=order_qty,
            interval_ns=interval_ns,
            max_steps=max_steps,
        )
        strategy_name = "Tiny Maker"
        strategy_label = "Replay"
        strategy_description = "Real HftBacktest replay of the existing tiny maker strategy."
    else:
        run_aggressive_replay_strategy(
            data_path=data_path,
            output_path=raw_output_path,
            tick_size=tick_size,
            lot_size=lot_size,
            maker_fee=maker_fee,
            taker_fee=taker_fee,
            order_qty=order_qty,
            interval_ns=interval_ns,
            max_steps=max_steps,
        )
        strategy_name = "Aggressive Replay"
        strategy_label = "Replay+"
        strategy_description = "Aggressive taker-style replay used to guarantee observable fills on short HFT samples."
    records = np.load(raw_output_path)["strategy"]
    report = build_analysis_report_from_hft_records(
        records=records,
        symbol=symbol,
        interval=interval,
        data_path=data_path,
        strategy_id=strategy_id,
        strategy_name=strategy_name,
        strategy_label=strategy_label,
        strategy_description=strategy_description,
        initial_capital=initial_capital,
        parameters={
            "initialCapital": initial_capital,
            "tickSize": tick_size,
            "lotSize": lot_size,
            "makerFee": maker_fee,
            "takerFee": taker_fee,
            "orderQty": order_qty,
            "intervalNs": interval_ns,
            "maxSteps": max_steps,
        },
    )
    reports_root.mkdir(parents=True, exist_ok=True)
    report_path = reports_root / report_filename(report, unique_suffix=uuid.uuid4().hex[:8])
    write_analysis_report(report_path, report)
    return report_index_item(report_path, report)
