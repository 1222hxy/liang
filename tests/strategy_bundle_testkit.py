from __future__ import annotations

from pathlib import Path
from textwrap import dedent


def manifest_text(
    strategy_id: str = "sample-alpha",
    *,
    parameters: str = "",
    extra: str = "",
) -> str:
    return dedent(
        f'''\
        schema = "liang.strategy-bundle"
        schema_version = 1
        id = "{strategy_id}"
        name = "Sample Alpha"
        description = "A causal test strategy."
        interface = "ctx-v1"

        [market]
        supported = ["spot", "futures"]
        default = "futures"

        [timeframes]
        supported = ["5m", "1h"]
        default = "1h"

        [universe]
        configurable = true
        default = ["BTCUSDT"]
        min_size = 1
        max_size = 4

        [risk]
        mode = "dynamic"
        clip_policy = "auto"

        [parameters]
        {parameters}
        {extra}
        '''
    )


def write_bundle(
    root: Path,
    name: str = "sample-alpha",
    *,
    strategy_id: str = "sample-alpha",
    manifest: str | None = None,
    strategy: str | None = None,
    with_lib: bool = False,
) -> Path:
    bundle = root / name
    bundle.mkdir()
    (bundle / "strategy.toml").write_text(
        manifest or manifest_text(strategy_id),
        encoding="utf-8",
        newline="\n",
    )
    (bundle / "strategy.py").write_text(
        (
            dedent(strategy)
            if strategy is not None
            else dedent(
                '''\
                def initialize(ctx):
                    ctx.state.setdefault("bars", 0)


                def on_bar(ctx):
                    ctx.state["bars"] += 1
                '''
            )
        ),
        encoding="utf-8",
        newline="\n",
    )
    tests = bundle / "tests"
    tests.mkdir()
    (tests / "test_strategy.py").write_text(
        "def test_bundle_placeholder():\n    assert True\n",
        encoding="utf-8",
        newline="\n",
    )
    if with_lib:
        lib = bundle / "lib"
        lib.mkdir()
        (lib / "signals.py").write_text(
            "def signal(value):\n    return value > 0\n",
            encoding="utf-8",
            newline="\n",
        )
    return bundle
