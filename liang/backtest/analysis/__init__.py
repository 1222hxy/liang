"""Backtest analysis, dataset ingestion, metrics, and report generation package."""
# ruff: noqa: F401

from __future__ import annotations

from ..binance_data import (
    download_public_zip,
    fetch_funding_rates,
    load_multi_symbol_market_data,
)
from .bundles import (generate_analysis_bundle, generate_l1_analysis_bundle, _l1_root_from_dataset_path, _l1_strategy_snapshot, _create_l1_strategy, generate_validation_bundle, generate_hft_backtest_analysis)
from .datasets import (list_hft_datasets, dataset_inventory, list_binance_kline_zips, list_csv_kline_files, import_csv_klines, parse_uploaded_kline_csv, infer_kline_field_mapping, normalize_csv_field_name, parse_csv_timestamp, safe_dataset_file_name, write_standard_kline_csv, read_standard_kline_csv, kline_zip_date, dataset_version, symbol_from_dataset_name, default_quality_fields, kline_quality_summary, prepare_binance_klines, load_price_bars, read_klines_from_zip, build_mock_price_bars, _load_futures_risk_data, iso_date, iso_timestamp, normalize_timestamp, interval_seconds)
from .metrics import (json_safe, build_config_snapshot, build_cost_audit, build_report_logs, enrich_trade_records, build_per_symbol_summary, build_price_correlations, _pearson, build_order_records, build_position_snapshots, stable_hash, precision_from_step, percent_return, approximate_sharpe, reliability_score_from_costs, sensitivity_rows, cost_warnings, hft_fills_from_records, hft_price_series_from_records, hft_markers_from_fills, last_point_per_time, hft_round_trips_from_fills, summarize_report, hft_parameter_set_id, build_drawdown_series, build_equity_comparison_series, build_monthly_return_series, safe_annualized_return)
from .presets import (REPORT_VERSION, ANALYSIS_NOTES, DEFAULT_MOCK_START, DEFAULT_MOCK_END, WarehouseDataUnavailableError, STRATEGY_PRESETS, normalize_custom_strategy, declared_script_universe, declared_script_config, _analysis_universe, _multi_market_inputs)
from .reports import (ensure_mock_reports, list_analysis_reports, write_analysis_report, _report_index_path, _write_json_atomic, load_analysis_report, enrich_analysis_report, _attach_runtime_report_artifacts, _revalidate_embedded_risk_evidence, export_trades_csv, _build_l1_analysis_report, _normalize_l1_trades, _l1_price_series, _report_price_bars, build_analysis_report, build_validation_report, _augment_futures_report, build_analysis_report_from_hft_records, report_filename, report_index_item)
from .simulation import (simulate_strategy, _optional_float_param, _runtime_engine_config, _funding_config, _risk_config, _simulate_futures_strategy, _simulate_runtime_strategy, _load_script_source, _simulate_script_strategy, _primary_bar_series, _runtime_artifacts_from_result)
