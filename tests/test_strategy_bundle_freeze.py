from __future__ import annotations

import base64
from pathlib import Path

import pytest

from liang.strategy_bundles import (
    BUNDLE_HASH_ALGORITHM,
    BundleChangedError,
    BundleValidationError,
    BundleVersionMismatchError,
    freeze_strategy_bundle,
)
from strategy_bundle_testkit import write_bundle


def test_freeze_captures_every_runtime_file_as_exact_base64(tmp_path: Path):
    bundle = write_bundle(tmp_path, with_lib=True)

    frozen = freeze_strategy_bundle(bundle)
    payload = frozen.snapshot.to_dict()

    assert frozen.manifest.id == "sample-alpha"
    assert payload["hashAlgorithm"] == BUNDLE_HASH_ALGORITHM
    assert [item["path"] for item in payload["files"]] == [
        "lib/signals.py",
        "strategy.py",
        "strategy.toml",
    ]
    for item in payload["files"]:
        assert base64.b64decode(item["contentBase64"]) == (
            bundle / item["path"]
        ).read_bytes()


def test_tests_fixtures_mtime_and_bundle_directory_do_not_change_runtime_hash(
    tmp_path: Path,
):
    bundle = write_bundle(tmp_path)
    first = freeze_strategy_bundle(bundle).snapshot.bundle_sha256
    (bundle / "tests" / "test_strategy.py").write_text("assert False\n", encoding="utf-8")
    fixtures = bundle / "fixtures"
    fixtures.mkdir()
    (fixtures / "bars.json").write_text("[]", encoding="utf-8")
    renamed = tmp_path / "renamed-location"
    bundle.rename(renamed)

    second = freeze_strategy_bundle(renamed).snapshot.bundle_sha256

    assert second == first


def test_expected_hash_is_an_optimistic_lock(tmp_path: Path):
    bundle = write_bundle(tmp_path)
    actual = freeze_strategy_bundle(bundle).snapshot.bundle_sha256

    assert freeze_strategy_bundle(
        bundle, expected_bundle_sha256=actual
    ).snapshot.bundle_sha256 == actual
    with pytest.raises(BundleVersionMismatchError) as captured:
        freeze_strategy_bundle(bundle, expected_bundle_sha256="0" * 64)
    assert captured.value.actual == actual


def test_freeze_retries_when_a_runtime_file_changes_mid_capture(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    import liang.strategy_bundles.freeze as module

    bundle = write_bundle(tmp_path)
    original = module._read_exact_file
    changed = False

    def changing_read(path: Path, expected):
        nonlocal changed
        content = original(path, expected)
        if path.name == "strategy.py" and not changed:
            path.write_bytes(content + b"\n# saved during freeze\n")
            changed = True
        return content

    monkeypatch.setattr(module, "_read_exact_file", changing_read)

    frozen = freeze_strategy_bundle(bundle, attempts=2)

    entrypoint = next(item for item in frozen.snapshot.files if item.path == "strategy.py")
    assert entrypoint.content.endswith(b"# saved during freeze\n")


def test_freeze_fails_after_repeated_concurrent_changes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    import liang.strategy_bundles.freeze as module

    bundle = write_bundle(tmp_path)
    original = module._read_exact_file

    def changing_read(path: Path, expected):
        content = original(path, expected)
        if path.name == "strategy.py":
            path.write_bytes(content + b"#")
        return content

    monkeypatch.setattr(module, "_read_exact_file", changing_read)

    with pytest.raises(BundleChangedError):
        freeze_strategy_bundle(bundle, attempts=2)


@pytest.mark.parametrize(
    "strategy",
    [
        "import httpx\ndef initialize(ctx): pass\ndef on_bar(ctx): pass\n",
        "from liang.risk import RiskPolicy\ndef initialize(ctx): pass\ndef on_bar(ctx): pass\n",
        "def initialize(ctx): pass\ndef on_bar(ctx): open('x')\n",
        "def prepare(all_bars): pass\ndef initialize(ctx): pass\ndef on_bar(ctx): pass\n",
    ],
)
def test_freeze_rejects_forbidden_imports_capabilities_and_prepare(
    tmp_path: Path,
    strategy: str,
):
    bundle = write_bundle(tmp_path, strategy=strategy)

    with pytest.raises(BundleValidationError) as captured:
        freeze_strategy_bundle(bundle)

    assert captured.value.diagnostics


def test_freeze_requires_strategy_tests(tmp_path: Path):
    bundle = write_bundle(tmp_path)
    (bundle / "tests" / "test_strategy.py").unlink()

    with pytest.raises(BundleValidationError) as captured:
        freeze_strategy_bundle(bundle)

    assert any(item.code == "TESTS_MISSING" for item in captured.value.diagnostics)


@pytest.mark.parametrize(
    ("strategy", "code"),
    [
        (
            "def initialize(ctx): yield ctx\ndef on_bar(ctx): pass\n",
            "INVALID_ENTRYPOINT_SIGNATURE",
        ),
        (
            "def initialize(ctx): pass\ndef on_bar(ctx): pass\non_bar = 3\n",
            "ENTRYPOINT_REBOUND",
        ),
        (
            "import liang_dependency_that_does_not_exist\n"
            "def initialize(ctx): pass\ndef on_bar(ctx): pass\n",
            "DEPENDENCY_UNAVAILABLE",
        ),
    ],
)
def test_freeze_rejects_invalid_lifecycle_and_missing_dependencies(
    tmp_path: Path,
    strategy: str,
    code: str,
):
    with pytest.raises(BundleValidationError) as captured:
        freeze_strategy_bundle(write_bundle(tmp_path, strategy=strategy))

    assert any(item.code == code for item in captured.value.diagnostics)
