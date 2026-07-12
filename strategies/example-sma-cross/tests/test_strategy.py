from pathlib import Path

from liang.strategy_bundles import freeze_strategy_bundle


def test_example_bundle_contract_is_valid():
    frozen = freeze_strategy_bundle(Path(__file__).parents[1])

    assert frozen.manifest.id == "example-sma-cross"
    assert frozen.snapshot.bundle_sha256
