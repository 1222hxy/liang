from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from liang.strategy.testing import load_frozen_bundle
from liang.strategy_bundles import freeze_strategy_bundle
from strategy_bundle_testkit import manifest_text, write_bundle


class FakeContext:
    def __init__(self) -> None:
        self.state: dict = {}
        self.callbacks: dict[str, list] = {"fill": [], "order_update": []}

    def on(self, event: str, callback) -> None:
        self.callbacks[event].append(callback)


def test_loader_runs_private_relative_helpers_and_exposes_deep_readonly_params(
    tmp_path: Path,
):
    parameters = '''
    [parameters.threshold]
    type = "number"
    title = "Threshold"
    default = 1.0
    minimum = 0.0
    maximum = 10.0
    '''
    strategy = '''
    from .lib.signals import signal
    from liang.strategy import OrderIntent

    def initialize(ctx):
        ctx.state.setdefault("hits", 0)

    def on_bar(ctx):
        if signal(ctx.params["threshold"]):
            ctx.state["hits"] += 1

    def on_fill(ctx, fill):
        ctx.state["fill"] = fill.client_order_id
    '''
    bundle = write_bundle(
        tmp_path,
        manifest=manifest_text(parameters=parameters),
        strategy=strategy,
        with_lib=True,
    )
    frozen = freeze_strategy_bundle(bundle)
    loaded = load_frozen_bundle(
        frozen.snapshot.to_dict(),
        params={"threshold": 2.0},
        strategy_id="sample-alpha",
        strategy_name="Sample Alpha",
    )
    ctx = FakeContext()
    ctx.params = loaded.params
    namespace = loaded._namespace.name
    try:
        loaded.initialize_context(ctx)
        loaded.on_bar(ctx)
        loaded.on_bar(ctx)

        assert ctx.state == {"hits": 2}
        assert len(ctx.callbacks["fill"]) == 1
        with pytest.raises(TypeError):
            loaded.params["threshold"] = 3.0
    finally:
        loaded.close()
    assert not any(name == namespace or name.startswith(f"{namespace}.") for name in sys.modules)


def test_loader_rejects_snapshot_content_tampering(tmp_path: Path):
    frozen = freeze_strategy_bundle(write_bundle(tmp_path))
    snapshot = frozen.snapshot.to_dict()
    snapshot["files"][0]["contentBase64"] = "cGFzcwo="

    with pytest.raises(ValueError, match="size mismatch|hash mismatch"):
        load_frozen_bundle(snapshot, strategy_id="sample-alpha")


def test_bundle_callbacks_use_runtime_callback_signature(tmp_path: Path):
    strategy = '''
    def initialize(ctx):
        pass

    def on_bar(ctx):
        pass

    def on_order_update(ctx, order):
        ctx.state["order"] = order.client_order_id
    '''
    frozen = freeze_strategy_bundle(write_bundle(tmp_path, strategy=strategy))
    loaded = load_frozen_bundle(frozen.snapshot.to_dict(), strategy_id="sample-alpha")
    ctx = FakeContext()
    loaded.initialize_context(ctx)

    ctx.callbacks["order_update"][0](ctx, SimpleNamespace(client_order_id="order-1"))

    assert ctx.state["order"] == "order-1"
    loaded.close()


def test_loader_resolves_manifest_defaults_and_accepts_installed_dependencies(
    tmp_path: Path,
):
    parameters = '''
    [parameters.lookback]
    type = "integer"
    title = "Lookback"
    default = 20
    minimum = 2
    maximum = 200
    '''
    strategy = '''
    import duckdb

    def initialize(ctx):
        ctx.state.setdefault("dependency", duckdb.__version__)

    def on_bar(ctx):
        pass
    '''
    frozen = freeze_strategy_bundle(write_bundle(
        tmp_path,
        manifest=manifest_text(parameters=parameters),
        strategy=strategy,
    ))
    loaded = load_frozen_bundle(
        frozen.snapshot.to_dict(),
        strategy_id="sample-alpha",
    )
    try:
        assert loaded.params["lookback"] == 20
        assert loaded.execution_environment["sha256"]
    finally:
        loaded.close()
