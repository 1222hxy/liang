"""Reproducible performance benchmark suite for LiangQuant.

Measures real, verifiable runtime metrics on the local machine:
1. Unified Runtime Bar Backtest throughput (bars/sec) with canonical Risk Gate.
2. Canonical Risk Gate ``evaluate_and_reserve`` latency (P50 / P95 / P99 in us).
3. DuckDB Bar Warehouse bulk Parquet write & 1h resample throughput.
4. Go ``l1-parquet`` helper round-trip throughput (if built).

Usage:
    .\\.venv\\Scripts\\python.exe scripts\\benchmark_engine.py
"""

from __future__ import annotations

import argparse
from decimal import Decimal
import json
import math
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from liang.backtest.analysis import simulate_strategy  # noqa: E402
from liang.backtest.warehouse import load_bars, write_month  # noqa: E402
from liang.risk import (  # noqa: E402
    AccountRiskSnapshot,
    ClipPolicy,
    DataQualitySnapshot,
    DataQualityStatus,
    DisasterState,
    DynamicRiskLevel,
    DynamicStateMultipliers,
    ExecutionBackend,
    HardRiskLimits,
    InstrumentRiskSnapshot,
    InstrumentTradingRules,
    OrderSide,
    PositionSide,
    PriceSource,
    RiskBudgetPolicy,
    RiskBudgetSnapshot,
    RiskCostPolicy,
    RiskGate,
    RiskGateRequest,
    RiskLedger,
    RiskMode,
    RiskOrderIntent,
    RiskPolicy,
    RiskScope,
    RiskSnapshot,
    RiskState,
    StrategyRiskProfile,
    evaluate_risk,
)
from liang.strategy_bundles import freeze_strategy_bundle  # noqa: E402


def _synthetic_bars(count: int, *, step_seconds: int = 3600) -> list[dict]:
    base_ts = 1_735_689_600  # 2025-01-01T00:00:00Z
    price = 62_000.0
    bars: list[dict] = []
    for idx in range(count):
        regime = 0.0014 * math.sin(idx / 42.0) + 0.0008 * math.cos(idx / 11.0)
        shock = 0.0035 * math.sin(idx / 7.0) * math.cos(idx / 19.0)
        open_p = price
        close_p = max(1_000.0, open_p * (1.0 + regime + shock))
        high_p = max(open_p, close_p) * (1.0 + 0.002 + abs(shock) * 0.4)
        low_p = min(open_p, close_p) * (1.0 - 0.002 - abs(shock) * 0.4)
        bars.append(
            {
                "time": base_ts + idx * step_seconds,
                "open": round(open_p, 2),
                "high": round(high_p, 2),
                "low": round(low_p, 2),
                "close": round(close_p, 2),
                "volume": round(120.0 + 40.0 * abs(math.sin(idx / 5.0)), 3),
                "quoteVolume": round(close_p * 120.0, 2),
                "trades": 450 + (idx % 120),
                "takerBuyVolume": 60.0,
            }
        )
        price = close_p
    return bars


def benchmark_bar_runtime(bar_count: int = 2_000) -> dict:
    bars = _synthetic_bars(bar_count, step_seconds=14_400)
    bundle_dir = ROOT / "strategies" / "btc-donchian-atr"
    frozen = freeze_strategy_bundle(bundle_dir)
    snapshot = frozen.snapshot.to_dict()
    params = frozen.manifest.resolved_params(
        {
            "entry_lookback": 24,
            "exit_lookback": 10,
            "atr_period": 14,
            "atr_stop_multiple": 2.25,
            "risk_per_trade": 0.01,
            "max_target_fraction": 0.8,
            "cooldown_bars": 2,
        }
    )
    strategy = {
        "id": frozen.manifest.id,
        "name": frozen.manifest.name,
        "market": "futures",
        "interface": "ctx-v1",
        "sourceKind": "bundle",
        "bundleSha256": frozen.snapshot.bundle_sha256,
        "bundleSnapshot": snapshot,
        "manifest": frozen.manifest.to_dict(),
        "parameters": {
            **params,
            "market": "futures",
            "leverage": 3.0,
            "marginMode": "cross",
            "makerFee": 0.0002,
            "takerFee": 0.0004,
            "slippageModel": "percent",
            "slippageRate": 0.0005,
            "bundleSnapshot": snapshot,
            "bundleSha256": frozen.snapshot.bundle_sha256,
            "strategyId": frozen.manifest.id,
            "sourceKind": "bundle",
        },
        "_symbol": "BTCUSDT",
        "_interval": "4h",
    }

    # Warmup
    simulate_strategy(bars=bars[:200], strategy=strategy, initial_capital=10_000.0)

    t0 = time.perf_counter()
    result = simulate_strategy(bars=bars, strategy=strategy, initial_capital=10_000.0)
    elapsed = time.perf_counter() - t0
    return {
        "bars": bar_count,
        "elapsedMs": round(elapsed * 1000.0, 2),
        "barsPerSec": round(bar_count / max(elapsed, 1e-9), 1),
        "trades": len(result.get("trades", [])),
    }


def benchmark_risk_gate(iterations: int = 2_000) -> dict:
    d = Decimal
    t0_ms = 1_735_689_600_000
    policy = RiskPolicy(
        policy_id="bench-policy",
        policy_version="bench-v1",
        model_version="risk-kernel-r1",
        created_at_ms=t0_ms - 1,
        risk_currency="USDT",
        timezone="UTC",
        default_risk_mode=RiskMode.DYNAMIC,
        default_clip_policy=ClipPolicy.AUTO,
        hard_limits=HardRiskLimits(
            max_leverage_multiple=d("20"),
            max_order_notional_amount=d("10000"),
            max_symbol_gross_notional_amount=d("20000"),
            max_account_gross_notional_amount=d("50000"),
            max_margin_utilization_ratio=d("0.8"),
            max_open_orders=20,
            max_snapshot_age_ms=5_000,
            halt_drawdown_ratio=d("0.5"),
            halt_margin_utilization_ratio=d("0.95"),
        ),
        budgets=RiskBudgetPolicy(
            account_risk_budget_amount=d("1000"),
            default_strategy_risk_budget_amount=d("1000"),
            default_symbol_risk_budget_amount=d("1000"),
            unprotected_budget_multiplier=d("1"),
        ),
        costs=RiskCostPolicy(
            round_trip_fee_ratio=d("0.001"),
            round_trip_slippage_ratio=d("0.002"),
            gap_latency_buffer_ratio=d("0.003"),
        ),
        state_multipliers=DynamicStateMultipliers(
            normal=d("1"),
            caution=d("0.5"),
            deleverage=d("0.1"),
            locked=d("0"),
        ),
        rules=(),
    )
    state = RiskState(
        state_id="bench-state-1",
        state_version=1,
        risk_currency="USDT",
        dynamic_level=DynamicRiskLevel.NORMAL,
        dynamic_multiplier=d("1"),
        disaster_state=DisasterState.CLEAR,
        reason_codes=(),
        entered_at_ms=t0_ms,
        last_transition_at_ms=t0_ms,
        evaluated_at_ms=t0_ms,
        minimum_hold_until_ms=None,
        recovery_conditions=(),
        manual_recovery_required=False,
        equity_high_watermark_amount=d("10000"),
        trading_day_start_ms=t0_ms,
        trading_day_start_equity_amount=d("10000"),
        consecutive_loss_count=0,
    )
    snapshot = RiskSnapshot(
        snapshot_id="bench-snap-1",
        run_id="bench-run-1",
        backend=ExecutionBackend.BAR,
        risk_currency="USDT",
        model_version="risk-kernel-r1",
        account=AccountRiskSnapshot(
            account_id="account-1",
            account_version="account-v1",
            equity_amount=d("10000"),
            wallet_balance_amount=d("10000"),
            available_balance_amount=d("9000"),
            initial_margin_amount=d("1000"),
            maintenance_margin_amount=d("100"),
            gross_notional_amount=d("0"),
            updated_at_ms=t0_ms,
            is_reconciled=True,
        ),
        strategies=(
            StrategyRiskProfile(
                strategy_id="btc-donchian-atr",
                policy_id="bench-policy",
                policy_version="bench-v1",
                risk_mode=RiskMode.DYNAMIC,
                clip_policy=ClipPolicy.AUTO,
                dynamic_risk_budget_amount=d("1000"),
            ),
        ),
        instruments=(
            InstrumentRiskSnapshot(
                symbol="BTCUSDT",
                mark_price=d("65000"),
                price_source=PriceSource.LAST,
                long_quantity=d("0"),
                short_quantity=d("0"),
                unprotected_quantity=d("0"),
                gross_notional_amount=d("0"),
                market_version="market-v1",
                data_quality=DataQualityStatus.HEALTHY,
                updated_at_ms=t0_ms,
            ),
        ),
        budgets=(
            RiskBudgetSnapshot(
                scope=RiskScope.ACCOUNT,
                account_id="account-1",
                strategy_id=None,
                symbol=None,
                order_id=None,
                position_risk_amount=d("0"),
                reserved_risk_amount=d("0"),
                unprotected_risk_amount=d("0"),
                gross_notional_amount=d("0"),
                dynamic_risk_limit_amount=d("1000"),
                hard_notional_limit_amount=d("50000"),
                data_version="account-budget-v1",
                updated_at_ms=t0_ms,
            ),
            RiskBudgetSnapshot(
                scope=RiskScope.STRATEGY,
                account_id="account-1",
                strategy_id="btc-donchian-atr",
                symbol=None,
                order_id=None,
                position_risk_amount=d("0"),
                reserved_risk_amount=d("0"),
                unprotected_risk_amount=d("0"),
                gross_notional_amount=d("0"),
                dynamic_risk_limit_amount=d("1000"),
                hard_notional_limit_amount=d("50000"),
                data_version="strategy-budget-v1",
                updated_at_ms=t0_ms,
            ),
            RiskBudgetSnapshot(
                scope=RiskScope.SYMBOL,
                account_id="account-1",
                strategy_id="btc-donchian-atr",
                symbol="BTCUSDT",
                order_id=None,
                position_risk_amount=d("0"),
                reserved_risk_amount=d("0"),
                unprotected_risk_amount=d("0"),
                gross_notional_amount=d("0"),
                dynamic_risk_limit_amount=d("1000"),
                hard_notional_limit_amount=d("20000"),
                data_version="symbol-budget-v1",
                updated_at_ms=t0_ms,
            ),
        ),
        orders=(),
        data_quality=DataQualitySnapshot(
            status=DataQualityStatus.HEALTHY,
            market_data_age_ms=0,
            account_data_age_ms=0,
            order_data_age_ms=0,
            reason_codes=(),
            source_version="quality-v1",
            as_of_ms=t0_ms,
        ),
        state=state,
        order_book_version="orders-v1",
        reconciliation_id="reconcile-v1",
        recovery_epoch=0,
        event_time_ms=t0_ms,
        generated_at_ms=t0_ms,
    )
    evaluation = evaluate_risk(policy, snapshot)
    rules = InstrumentTradingRules(
        contract_multiplier=d("1"),
        quantity_step=d("0.001"),
        minimum_quantity=d("0.001"),
        minimum_notional_amount=d("10"),
    )

    latencies_us: list[float] = []
    for idx in range(iterations):
        ledger = RiskLedger(snapshot)
        gate = RiskGate(policy, ledger)
        request = RiskGateRequest(
            snapshot=snapshot,
            evaluation=evaluation,
            intent=RiskOrderIntent(
                intent_id=f"intent-{idx}",
                engine_order_id=f"engine-{idx}",
                reservation_id=f"res-{idx}",
                account_id="account-1",
                strategy_id="btc-donchian-atr",
                symbol="BTCUSDT",
                side=OrderSide.BUY,
                position_side=PositionSide.LONG,
                quantity=d("0.05"),
                reference_price=d("65000"),
                leverage_multiple=d("3"),
                reduce_only=False,
                risk_mode=RiskMode.DYNAMIC,
                clip_policy=ClipPolicy.AUTO,
                liquidity_quantity_limit=d("10"),
                protection_plan=None,
                audit_reason="benchmark",
                submitted_at_ms=t0_ms + 1,
            ),
            trading_rules=rules,
        )
        t0 = time.perf_counter()
        gate.evaluate_and_reserve(
            request,
            decision_id=f"dec-{idx}",
            reservation_event_id=f"res-ev-{idx}",
        )
        latencies_us.append((time.perf_counter() - t0) * 1_000_000.0)

    latencies_us.sort()
    p50 = statistics.median(latencies_us)
    p95 = latencies_us[int(len(latencies_us) * 0.95)]
    p99 = latencies_us[int(len(latencies_us) * 0.99)]
    return {
        "iterations": iterations,
        "p50Us": round(p50, 1),
        "p95Us": round(p95, 1),
        "p99Us": round(p99, 1),
        "evalsPerSec": round(1_000_000.0 / max(statistics.mean(latencies_us), 1e-6), 1),
    }


def benchmark_duckdb_warehouse(row_count: int = 10_000) -> dict:
    bars = _synthetic_bars(row_count, step_seconds=60)
    with tempfile.TemporaryDirectory(prefix="liang-bench-wh-") as tmp:
        root = Path(tmp)
        t0 = time.perf_counter()
        write_month("BTCUSDT", bars, root=root, market="futures")
        write_s = time.perf_counter() - t0

        t1 = time.perf_counter()
        resampled = load_bars(
            "BTCUSDT",
            "1h",
            bars[0]["time"],
            bars[-1]["time"],
            root=root,
            market="futures",
        )
        read_s = time.perf_counter() - t1

    return {
        "rows": row_count,
        "writeMs": round(write_s * 1000.0, 2),
        "writeRowsPerSec": round(row_count / max(write_s, 1e-9), 1),
        "resample1hBars": len(resampled),
        "resampleMs": round(read_s * 1000.0, 2),
    }


def benchmark_go_l1_parquet(event_count: int = 10_000) -> dict | None:
    from liang.marketdata.l1.storage import (
        ParquetEventWriter,
        _resolve_helper,
        load_l1_events,
    )

    try:
        helper = _resolve_helper()
    except Exception:
        return None

    base_ns = 1_735_689_600_000_000_000
    rows = [
        {
            "venue": "binance",
            "market": "usdm_futures",
            "symbol": "BTCUSDT",
            "event_type": "bbo",
            "event_id": f"bbo-{i}",
            "session_id": "bench-session",
            "segment_id": "bench-segment",
            "source": "benchmark",
            "exchange_ts_ns": base_ns + i * 100_000_000 - 1_000,
            "local_receive_ts_ns": base_ns + i * 100_000_000,
            "receive_seq": i + 1,
            "rule_version": "rules-1",
            "sequence_last": 1_000 + i,
            "bid_price_ticks": 650_000 + (i % 50),
            "bid_quantity_lots": 1_500,
            "ask_price_ticks": 650_001 + (i % 50),
            "ask_quantity_lots": 1_200,
            "quality": "match",
        }
        for i in range(event_count)
    ]
    with tempfile.TemporaryDirectory(prefix="liang-bench-l1-") as tmp:
        root = Path(tmp)
        t0 = time.perf_counter()
        writer = ParquetEventWriter(root, helper_path=helper)
        writer.set_rules("BTCUSDT", {"tickSize": "0.1", "stepSize": "0.001"})
        for row in rows:
            writer.write(row)
        writer.close()
        write_s = time.perf_counter() - t0

        t1 = time.perf_counter()
        loaded = load_l1_events(root, symbol="BTCUSDT", helper_path=helper)
        read_s = time.perf_counter() - t1

    return {
        "events": len(loaded),
        "writeMs": round(write_s * 1000.0, 2),
        "readMs": round(read_s * 1000.0, 2),
        "roundTripEventsPerSec": round(len(loaded) / max(write_s + read_s, 1e-9), 1),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run LiangQuant performance benchmarks.")
    parser.add_argument("--bars", type=int, default=2_000)
    parser.add_argument("--risk-iters", type=int, default=2_000)
    parser.add_argument("--warehouse-rows", type=int, default=10_000)
    parser.add_argument("--l1-events", type=int, default=10_000)
    parser.add_argument("--json", action="store_true", help="Output JSON only.")
    args = parser.parse_args()

    results = {
        "environment": {
            "python": platform.python_version(),
            "os": f"{platform.system()} {platform.release()}",
            "machine": platform.machine(),
        },
        "barRuntime": benchmark_bar_runtime(args.bars),
        "riskGate": benchmark_risk_gate(args.risk_iters),
        "duckdbWarehouse": benchmark_duckdb_warehouse(args.warehouse_rows),
        "goL1Parquet": benchmark_go_l1_parquet(args.l1_events),
    }

    if args.json:
        print(json.dumps(results, indent=2))
        return 0

    br = results["barRuntime"]
    rg = results["riskGate"]
    wh = results["duckdbWarehouse"]
    l1 = results["goL1Parquet"]

    print(
        f"Environment: Python {results['environment']['python']} | "
        f"{results['environment']['os']} ({results['environment']['machine']})\n"
    )
    print("| Benchmark | Workload | Latency / Time | Throughput |")
    print("| --- | --- | --- | --- |")
    print(
        f"| Unified Runtime Bar Backtest (`btc-donchian-atr` + Risk Gate) "
        f"| {br['bars']:,} bars ({br['trades']} trades) "
        f"| {br['elapsedMs']:.1f} ms | {br['barsPerSec']:,.0f} bars/s |"
    )
    print(
        f"| Canonical Risk Gate (`evaluate_and_reserve`) "
        f"| {rg['iterations']:,} evals "
        f"| P50 {rg['p50Us']:.1f} us / P99 {rg['p99Us']:.1f} us "
        f"| {rg['evalsPerSec']:,.0f} evals/s |"
    )
    print(
        f"| DuckDB Bar Warehouse (ZSTD Parquet write + 1h resample) "
        f"| {wh['rows']:,} 1m bars "
        f"| write {wh['writeMs']:.1f} ms / resample {wh['resampleMs']:.1f} ms "
        f"| {wh['writeRowsPerSec']:,.0f} rows/s |"
    )
    if l1 is not None:
        print(
            f"| Go `l1-parquet` Helper (Parquet write + read round-trip) "
            f"| {l1['events']:,} L1 events "
            f"| write {l1['writeMs']:.1f} ms / read {l1['readMs']:.1f} ms "
            f"| {l1['roundTripEventsPerSec']:,.0f} events/s |"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
