from __future__ import annotations

from pathlib import Path

from liang.strategy_bundles import freeze_strategy_bundle, migrate_legacy_strategy


def test_migration_is_non_destructive_and_preserves_legacy_source(tmp_path: Path):
    source = (
        "set_strategy_config(market='spot')\n"
        "set_universe(['BTCUSDT'])\n"
        "def initialize(context):\n    pass\n"
        "def handle_data(context, data):\n    pass\n"
    )
    legacy = tmp_path / "old_alpha.py"
    legacy.write_text(source, encoding="utf-8")

    result = migrate_legacy_strategy("old_alpha.py", root=tmp_path)
    bundle = tmp_path / "old-alpha"

    assert legacy.read_text(encoding="utf-8") == source
    assert result.status == "manual-migration-required"
    assert (bundle / "fixtures" / "legacy_strategy.py").read_text(encoding="utf-8") == source
    assert freeze_strategy_bundle(bundle).manifest.id == "old-alpha"
