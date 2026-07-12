from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest
from fastapi.testclient import TestClient

from liang.api import app
from liang.strategy_bundles.discovery import list_strategy_descriptors
from strategy_bundle_testkit import manifest_text, write_bundle


def test_discovery_returns_v2_bundle_descriptor_with_legacy_aliases(tmp_path: Path):
    write_bundle(tmp_path, with_lib=True)

    item = list_strategy_descriptors(root=tmp_path)[0]

    assert item["strategyId"] == "sample-alpha"
    assert item["id"] == "sample-alpha"
    assert item["sourceKind"] == "bundle"
    assert item["interface"] == "ctx-v1"
    assert item["bundlePath"] == "sample-alpha"
    assert item["bundleSha256"] == item["sourceSha256"]
    assert item["runtimeFileCount"] == 3
    assert item["ready"] is True
    assert item["syntaxOk"] is True
    assert item["declaredUniverse"] == ["BTCUSDT"]
    assert item["manifest"]["risk"]["enforcementStatus"] == "declared-only"
    assert item["diagnostics"][0]["code"] == "RISK_DECLARATION_NOT_ENFORCED"


def test_duplicate_manifest_ids_make_every_copy_unrunnable(tmp_path: Path):
    write_bundle(tmp_path, "first-location", strategy_id="duplicate")
    write_bundle(tmp_path, "second-location", strategy_id="duplicate")

    items = list_strategy_descriptors(root=tmp_path)

    assert len(items) == 2
    assert all(item["ready"] is False for item in items)
    assert all(
        any(diagnostic["code"] == "DUPLICATE_STRATEGY_ID" for diagnostic in item["diagnostics"])
        for item in items
    )


def test_invalid_bundle_does_not_hide_valid_bundle(tmp_path: Path):
    write_bundle(tmp_path, "valid", strategy_id="valid")
    invalid = tmp_path / "invalid"
    invalid.mkdir()
    (invalid / "strategy.toml").write_text("schema = [", encoding="utf-8")

    items = {item["bundlePath"]: item for item in list_strategy_descriptors(root=tmp_path)}

    assert items["valid"]["ready"] is True
    assert items["invalid"]["ready"] is False
    assert {item["code"] for item in items["invalid"]["diagnostics"]} >= {
        "ENTRYPOINT_MISSING",
        "TESTS_MISSING",
    }


def test_discovery_combines_bundle_and_read_only_legacy_file(tmp_path: Path):
    write_bundle(tmp_path)
    (tmp_path / "old_alpha.py").write_text(
        "def initialize(context):\n    pass\n",
        encoding="utf-8",
    )

    items = {item["sourceKind"]: item for item in list_strategy_descriptors(root=tmp_path)}

    assert set(items) == {"bundle", "legacy-file"}
    legacy = items["legacy-file"]
    assert legacy["strategyId"] == "legacy:old_alpha.py"
    assert legacy["interface"] == "script-facade-v1"
    assert legacy["bundleSha256"] == legacy["sourceSha256"]


def test_local_strategy_endpoint_exposes_descriptor_schema_version(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    write_bundle(tmp_path)
    monkeypatch.setattr("liang.local_strategies.STRATEGIES_ROOT", tmp_path)

    response = TestClient(app).get("/api/strategies/local")

    assert response.status_code == 200
    assert response.json()["schemaVersion"] == 2
    assert response.json()["strategies"][0]["strategyId"] == "sample-alpha"


def test_bundle_symlink_is_rejected_without_following_it(tmp_path: Path):
    target_root = tmp_path / "target"
    target_root.mkdir()
    write_bundle(target_root)
    link_root = tmp_path / "scan"
    link_root.mkdir()
    link = link_root / "linked-bundle"
    try:
        os.symlink(target_root / "sample-alpha", link, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")

    item = list_strategy_descriptors(root=link_root)[0]

    assert item["ready"] is False
    assert item["diagnostics"][0]["code"] == "REPARSE_POINT_REJECTED"


@pytest.mark.skipif(os.name != "nt", reason="Windows junction behavior")
def test_bundle_junction_is_rejected_without_following_it(tmp_path: Path):
    target_root = tmp_path / "target"
    target_root.mkdir()
    write_bundle(target_root)
    link_root = tmp_path / "scan"
    link_root.mkdir()
    link = link_root / "junction-bundle"
    created = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target_root / "sample-alpha")],
        capture_output=True,
        check=False,
        text=True,
    )
    if created.returncode != 0:
        pytest.skip(f"junction creation unavailable: {created.stderr or created.stdout}")
    try:
        item = list_strategy_descriptors(root=link_root)[0]

        assert item["ready"] is False
        assert item["diagnostics"][0]["code"] == "REPARSE_POINT_REJECTED"
    finally:
        os.rmdir(link)


def test_manifest_config_is_not_inferred_from_strategy_source(tmp_path: Path):
    manifest = manifest_text().replace('default = "futures"', 'default = "spot"', 1)
    strategy = (
        "def initialize(ctx):\n    pass\n\n"
        "def on_bar(ctx):\n    ctx.state['market'] = 'futures'\n"
    )
    write_bundle(tmp_path, manifest=manifest, strategy=strategy)

    item = list_strategy_descriptors(root=tmp_path)[0]

    assert item["manifest"]["market"]["default"] == "spot"
