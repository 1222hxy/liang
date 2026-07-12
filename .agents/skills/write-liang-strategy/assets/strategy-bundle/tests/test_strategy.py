from pathlib import Path

from liang.strategy.testing import load_frozen_bundle
from liang.strategy_bundles import freeze_strategy_bundle


def test_template_bundle_freezes_and_loads_private_helpers():
    frozen = freeze_strategy_bundle(Path(__file__).parents[1])
    loaded = load_frozen_bundle(
        frozen.snapshot.to_dict(),
        params=frozen.manifest.resolved_params(),
        strategy_id=frozen.manifest.id,
        strategy_name=frozen.manifest.name,
        market=frozen.manifest.market.default,
    )
    try:
        assert loaded.id == "template-strategy"
        assert loaded.params["fast_period"] == 10
    finally:
        loaded.close()
