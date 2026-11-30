"""Zero-API-key offline end-to-end demo for LiangQuant.

Runs the full research pipeline without network access or exchange credentials:
1. Loads the bundled 4h BTCUSDT sample CSV and audits bar data quality.
2. Freezes the immutable ``btc-donchian-atr`` ctx-v1 Strategy Bundle.
3. Executes a unified-kernel Bar backtest with canonical Risk Gate enforcement.
4. Runs the robustness validation suite (Cost Sensitivity, Purged/Embargoed
   Walk-Forward, Parameter Sensitivity, Monte Carlo, and Overfitting / PBO).
5. Persists normalized reports under ``reports/backtests/`` so the React
   Quant Workbench can inspect them immediately.

Usage:
    .\\.venv\\Scripts\\python.exe scripts\\run_offline_demo.py
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from pathlib import Path
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from liang.backtest.analysis import (  # noqa: E402
    build_analysis_report,
    build_validation_report,
    kline_quality_summary,
    read_standard_kline_csv,
    report_filename,
    write_analysis_report,
)
from liang.strategy_bundles import freeze_strategy_bundle  # noqa: E402

DEFAULT_DATASET = ROOT / "examples" / "sample_data" / "BTCUSDT-4h-sample.csv"
DEFAULT_BUNDLE = ROOT / "strategies" / "btc-donchian-atr"
DEFAULT_OUTPUT_DIR = ROOT / "reports" / "backtests"


def _fmt_pct(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:+.2f}%"


def _fmt_num(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    return f"{value:.{digits}f}"


def run_demo(
    *,
    dataset_path: Path = DEFAULT_DATASET,
    bundle_dir: Path = DEFAULT_BUNDLE,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    initial_capital: float = 10_000.0,
    write_reports: bool = True,
) -> dict:
    t0 = time.perf_counter()
    bars = read_standard_kline_csv(dataset_path, symbol="BTCUSDT", interval="4h")
    quality = kline_quality_summary(bars, interval="4h")

    frozen = freeze_strategy_bundle(bundle_dir)
    bundle_snapshot = frozen.snapshot.to_dict()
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

    strategy_spec = {
        "id": frozen.manifest.id,
        "name": frozen.manifest.name,
        "description": frozen.manifest.description,
        "parameterSetId": "offline-demo",
        "parameterLabel": "Offline Demo",
        "market": "futures",
        "interface": "ctx-v1",
        "sourceKind": "bundle",
        "bundlePath": bundle_dir.name,
        "bundleSha256": frozen.snapshot.bundle_sha256,
        "manifest": frozen.manifest.to_dict(),
        "bundleSnapshot": bundle_snapshot,
        "riskDeclaration": {
            **frozen.manifest.risk.to_dict(),
            "enforcementStatus": "enforced",
        },
        "parameters": {
            **params,
            "market": "futures",
            "leverage": 3.0,
            "marginMode": "cross",
            "makerFee": 0.0002,
            "takerFee": 0.0004,
            "slippageModel": "percent",
            "slippageRate": 0.0005,
            "bundleSnapshot": bundle_snapshot,
            "bundleSha256": frozen.snapshot.bundle_sha256,
            "strategyId": frozen.manifest.id,
            "sourceKind": "bundle",
        },
    }

    bt_start = time.perf_counter()
    backtest_report = build_analysis_report(
        bars=bars,
        strategy=deepcopy(strategy_spec),
        symbol="BTCUSDT",
        interval="4h",
        initial_capital=initial_capital,
        data_files=[dataset_path.relative_to(ROOT).as_posix()],
        source_mode="local-kline",
    )
    bt_elapsed = time.perf_counter() - bt_start

    val_start = time.perf_counter()
    validation_config = {
        "folds": 2,
        "window": "rolling",
        "purgeBars": 2,
        "embargoBars": 1,
        "monteCarloIterations": 12,
        "monteCarloSeed": 17,
        "monteCarloBlockSize": 6,
        "pboBlocks": 4,
        "paramAxes": {
            "entry_lookback": [18, 28],
            "exit_lookback": [8, 12],
        },
    }
    validation_report = build_validation_report(
        bars=bars,
        strategy=deepcopy(strategy_spec),
        symbol="BTCUSDT",
        interval="4h",
        initial_capital=initial_capital,
        data_files=[dataset_path.relative_to(ROOT).as_posix()],
        source_mode="local-kline",
        validation_config=validation_config,
    )
    val_elapsed = time.perf_counter() - val_start

    written_paths: list[Path] = []
    if write_reports:
        output_dir.mkdir(parents=True, exist_ok=True)
        bt_path = output_dir / report_filename(
            backtest_report, unique_suffix=f"demo-{uuid.uuid4().hex[:6]}"
        )
        val_path = output_dir / report_filename(
            validation_report, unique_suffix=f"val-{uuid.uuid4().hex[:6]}"
        )
        write_analysis_report(bt_path, backtest_report)
        write_analysis_report(val_path, validation_report)
        written_paths.extend([bt_path, val_path])

    total_elapsed = time.perf_counter() - t0
    summary = backtest_report["summary"]
    val_block = validation_report.get("validation", {})
    wf = val_block.get("walkForward", {})
    mc = val_block.get("monteCarlo", {})
    pbo = val_block.get("overfitting", {})

    print("=" * 72)
    print("LiangQuant Offline Research & Validation Demo (Zero API Keys Required)")
    print("=" * 72)
    print(f"Dataset          : {dataset_path.relative_to(ROOT).as_posix()} ({len(bars)} bars @ 4h)")
    print(
        f"Data Quality     : {quality.get('qualityStatus', 'Ready')} "
        f"(score={quality.get('qualityScore', 0.0):.1f}, "
        f"gaps={quality.get('missingBars', 0)}, duplicates={quality.get('duplicateBars', 0)})"
    )
    print(
        f"Strategy Bundle  : {frozen.manifest.id} ({frozen.manifest.interface}) "
        f"sha256={frozen.snapshot.bundle_sha256[:12]}..."
    )
    print(
        f"Risk Gate        : {backtest_report.get('riskEnforcementStatus', 'unknown')} "
        f"(mode={frozen.manifest.risk.mode}, clip={frozen.manifest.risk.clip_policy})"
    )
    print("-" * 72)
    print("1) Unified Kernel Bar Backtest")
    print(f"   Initial Capital : ${summary['initialCapital']:,.2f}")
    print(f"   Final Capital   : ${summary['finalCapital']:,.2f}")
    print(f"   Total Return    : {_fmt_pct(summary.get('totalReturn'))}")
    print(f"   Max Drawdown    : {_fmt_pct(summary.get('maxDrawdown'))}")
    print(f"   Sharpe Ratio    : {_fmt_num(summary.get('sharpeRatio'))}")
    print(f"   Trades          : {summary.get('tradeCount', 0)} (winRate={_fmt_pct(summary.get('winRate'))})")
    print(f"   Runtime         : {bt_elapsed * 1000:.1f} ms ({len(bars) / max(bt_elapsed, 1e-6):,.0f} bars/s)")
    print("-" * 72)
    print("2) Out-of-Sample & Robustness Validation Suite")
    wf_folds = wf.get("folds") or []
    oos_returns = [
        fold.get("oos", {}).get("totalReturn")
        for fold in wf_folds
        if isinstance(fold, dict) and fold.get("oos", {}).get("totalReturn") is not None
    ]
    avg_oos = sum(oos_returns) / len(oos_returns) if oos_returns else None
    print(
        f"   Walk-Forward    : {len(wf_folds)} {wf.get('window', 'rolling')} folds "
        f"(purge={validation_config['purgeBars']}, embargo={validation_config['embargoBars']}), "
        f"avg OOS return={_fmt_pct(avg_oos)}, "
        f"OOS consistency={_fmt_pct(wf.get('oosConsistency'))}"
    )
    mc_methods = mc.get("methods") or {}
    mc_block = mc_methods.get("blockBootstrap") or {}
    mc_quantiles = mc_block.get("totalReturn") or mc_block.get("returnQuantiles") or {}
    print(
        f"   Monte Carlo     : {mc.get('iterations', 0)} iters "
        f"({', '.join(mc_methods.keys()) if isinstance(mc_methods, dict) else 'n/a'})"
        + (
            f", P05={_fmt_pct(mc_quantiles.get('p05'))}, "
            f"P50={_fmt_pct(mc_quantiles.get('p50'))}, "
            f"P95={_fmt_pct(mc_quantiles.get('p95'))}"
            if mc_quantiles
            else ""
        )
    )
    print(
        f"   Overfitting     : trials={pbo.get('trials', 0)}, "
        f"PBO={_fmt_num(pbo.get('pbo'), 3)}, "
        f"DSR={_fmt_num(pbo.get('deflatedSharpe'), 3)}"
    )
    print(f"   Runtime         : {val_elapsed:.2f} s")
    print("-" * 72)
    if written_paths:
        print("Normalized Workbench Reports:")
        for p in written_paths:
            print(f"   - {p.relative_to(ROOT).as_posix()}")
    print(f"Total Demo Time  : {total_elapsed:.2f} s")
    print("=" * 72)
    return {
        "summary": summary,
        "quality": quality,
        "validation": val_block,
        "reports": [p.as_posix() for p in written_paths],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the LiangQuant zero-API-key offline demo.")
    parser.add_argument("--no-write", action="store_true", help="Skip writing reports to reports/backtests/.")
    parser.add_argument("--capital", type=float, default=10_000.0, help="Initial capital in USDT.")
    args = parser.parse_args()
    run_demo(initial_capital=args.capital, write_reports=not args.no_write)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
