"""Non-destructive assistant for moving legacy facade files into Bundles."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from ..backtest.analysis import declared_script_config, declared_script_universe
from ..local_strategies import STRATEGIES_ROOT, read_local_strategy


@dataclass(frozen=True, slots=True)
class MigrationResult:
    source_path: str
    bundle_path: str
    strategy_id: str
    status: str
    diagnostics: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "sourcePath": self.source_path,
            "bundlePath": self.bundle_path,
            "strategyId": self.strategy_id,
            "status": self.status,
            "diagnostics": list(self.diagnostics),
        }


def migrate_legacy_strategy(
    source_path: str,
    *,
    root: Path | None = None,
    output: str | None = None,
) -> MigrationResult:
    strategy_root = root or STRATEGIES_ROOT
    source_name = Path(source_path).name
    frozen = read_local_strategy(source_name, root=strategy_root)
    source = str(frozen["sourceCode"])
    strategy_id = Path(source_name).stem.lower().replace("_", "-")
    target_name = output or strategy_id
    target = strategy_root / target_name
    if target.exists():
        raise FileExistsError(f"migration target already exists: {target_name}")
    config = declared_script_config(source)
    universe = declared_script_universe(source)
    market = str(config.get("market") or "futures")
    diagnostics = [
        "Legacy facade logic requires manual ctx-v1 conversion; the original source is preserved in fixtures/.",
        "Replace the migration_pending guard, then run Bundle validation and parity backtests.",
    ]
    if not universe:
        universe = ["BTCUSDT"]
        diagnostics.append("No literal set_universe declaration was found; BTCUSDT is a placeholder.")
    target.mkdir(parents=False)
    (target / "tests").mkdir()
    (target / "fixtures").mkdir()
    manifest = _manifest_text(strategy_id, Path(source_name).stem, market, universe)
    entrypoint = '''\
def initialize(ctx):
    ctx.state.setdefault("migration_pending", True)


def on_bar(ctx):
    if ctx.state.get("migration_pending"):
        raise RuntimeError("Complete the legacy-to-ctx-v1 migration before running this Bundle")
'''
    test_source = '''\
from pathlib import Path

from liang.strategy_bundles import freeze_strategy_bundle


def test_bundle_contract_is_valid():
    freeze_strategy_bundle(Path(__file__).parents[1])
'''
    (target / "strategy.toml").write_text(manifest, encoding="utf-8", newline="\n")
    (target / "strategy.py").write_text(entrypoint, encoding="utf-8", newline="\n")
    (target / "tests" / "test_strategy.py").write_text(
        test_source,
        encoding="utf-8",
        newline="\n",
    )
    (target / "fixtures" / "legacy_strategy.py").write_text(
        source,
        encoding="utf-8",
        newline="\n",
    )
    return MigrationResult(
        source_path=source_name,
        bundle_path=target_name,
        strategy_id=strategy_id,
        status="manual-migration-required",
        diagnostics=tuple(diagnostics),
    )


def _manifest_text(strategy_id: str, name: str, market: str, universe: list[str]) -> str:
    symbols = ", ".join(json.dumps(item) for item in universe)
    return f'''\
schema = "liang.strategy-bundle"
schema_version = 1
id = {json.dumps(strategy_id)}
name = {json.dumps(name)}
description = "Migrated legacy strategy; manual ctx-v1 conversion required."
interface = "ctx-v1"

[market]
supported = [{json.dumps(market)}]
default = {json.dumps(market)}

[timeframes]
supported = ["1h"]
default = "1h"

[universe]
configurable = true
default = [{symbols}]
min_size = 1
max_size = {max(1, len(universe))}

[risk]
mode = "dynamic"
clip_policy = "auto"

[parameters]
'''
