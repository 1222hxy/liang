from __future__ import annotations

import pytest

from liang.strategy_bundles import BundleValidationError, parse_strategy_manifest
from strategy_bundle_testkit import manifest_text


def test_manifest_parses_all_v1_parameter_types_and_resolves_overrides():
    parameters = '''
    [parameters.lookback]
    type = "integer"
    title = "Lookback"
    default = 20
    minimum = 2
    maximum = 200
    step = 1

    [parameters.fraction]
    type = "number"
    title = "Fraction"
    default = 0.25
    minimum = 0.0
    maximum = 1.0
    step = 0.05

    [parameters.enabled]
    type = "boolean"
    title = "Enabled"
    default = true

    [parameters.label]
    type = "string"
    title = "Label"
    default = "alpha"
    min_length = 1
    max_length = 20

    [parameters.mode]
    type = "enum"
    title = "Mode"
    default = "close"
    choices = ["close", "confirmed"]
    '''

    manifest = parse_strategy_manifest(
        manifest_text(parameters=parameters).encode(),
        bundle_path="sample-alpha",
    )

    assert manifest.id == "sample-alpha"
    assert manifest.market.default == "futures"
    assert manifest.universe.default == ("BTCUSDT",)
    assert manifest.risk.to_dict() == {
        "mode": "dynamic",
        "clipPolicy": "auto",
        "enforcementStatus": "declared-only",
    }
    assert manifest.resolved_params({"lookback": 30, "mode": "confirmed"}) == {
        "lookback": 30,
        "fraction": 0.25,
        "enabled": True,
        "label": "alpha",
        "mode": "confirmed",
    }


@pytest.mark.parametrize(
    ("replacement", "code"),
    [
        ("schema_version = 2", "MANIFEST_SCHEMA_UNSUPPORTED"),
        ('id = "Bad ID"', "INVALID_STRATEGY_ID"),
        ('supported = ["futures", "futures"]', "INVALID_MANIFEST_FIELD"),
        ('mode = "off"', "INVALID_MANIFEST_FIELD"),
        ('clip_policy = "ignore"', "INVALID_MANIFEST_FIELD"),
    ],
)
def test_manifest_rejects_invalid_contract_values(replacement: str, code: str):
    source = manifest_text()
    if replacement.startswith("schema_version"):
        source = source.replace("schema_version = 1", replacement)
    elif replacement.startswith("id"):
        source = source.replace('id = "sample-alpha"', replacement)
    elif replacement.startswith("supported"):
        source = source.replace('supported = ["spot", "futures"]', replacement)
    elif replacement.startswith("mode"):
        source = source.replace('mode = "dynamic"', replacement)
    else:
        source = source.replace('clip_policy = "auto"', replacement)

    with pytest.raises(BundleValidationError) as captured:
        parse_strategy_manifest(source.encode(), bundle_path="sample-alpha")

    assert captured.value.diagnostics[0].code == code


def test_manifest_rejects_unknown_fields_and_platform_owned_risk_limits():
    source = manifest_text().replace(
        'clip_policy = "auto"',
        'clip_policy = "auto"\nmax_order_notional = 100',
    )

    with pytest.raises(BundleValidationError) as captured:
        parse_strategy_manifest(source.encode(), bundle_path="sample-alpha")

    diagnostic = captured.value.diagnostics[0]
    assert diagnostic.code == "INVALID_MANIFEST_FIELD"
    assert "max_order_notional" in diagnostic.message


def test_parameter_defaults_and_overrides_are_strictly_typed():
    parameters = '''
    [parameters.lookback]
    type = "integer"
    title = "Lookback"
    default = 20
    minimum = 2
    maximum = 200
    '''
    manifest = parse_strategy_manifest(manifest_text(parameters=parameters).encode())

    with pytest.raises(TypeError, match="must be an integer"):
        manifest.resolved_params({"lookback": True})
    with pytest.raises(ValueError, match="above maximum"):
        manifest.resolved_params({"lookback": 201})
    with pytest.raises(ValueError, match="unknown strategy parameter"):
        manifest.resolved_params({"missing": 1})


def test_manifest_rejects_utf8_bom_and_invalid_toml():
    with pytest.raises(BundleValidationError) as bom:
        parse_strategy_manifest(b"\xef\xbb\xbf" + manifest_text().encode())
    assert bom.value.diagnostics[0].code == "INVALID_UTF8"

    with pytest.raises(BundleValidationError) as invalid:
        parse_strategy_manifest(b"schema = [")
    assert invalid.value.diagnostics[0].code == "MANIFEST_INVALID_TOML"
