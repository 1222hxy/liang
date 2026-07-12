from __future__ import annotations

from decimal import Decimal

import pytest

from liang.risk import ClipPolicy, RiskMode
from liang.strategy import RiskSnapshot, StrategyRiskProfile
from liang.strategy_bundles import (
    BundleValidationError,
    build_strategy_risk_profile,
    clip_policy_from_manifest,
    parse_strategy_manifest,
    risk_mode_from_manifest,
)
from liang.strategy_bundles.contracts import RiskDeclaration
from strategy_bundle_testkit import manifest_text


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("dynamic", RiskMode.DYNAMIC),
        ("guardrail_only", RiskMode.GUARDRAIL_ONLY),
    ],
)
def test_bundle_risk_mode_mapping_is_exact(raw: str, expected: RiskMode):
    assert risk_mode_from_manifest(raw) is expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("auto", ClipPolicy.AUTO),
        ("all_or_none", ClipPolicy.ALL_OR_NONE),
    ],
)
def test_bundle_clip_policy_mapping_is_exact(raw: str, expected: ClipPolicy):
    assert clip_policy_from_manifest(raw) is expected


@pytest.mark.parametrize("raw", ["Dynamic", "guardrail-only", "AUTO", " auto ", 1])
def test_bundle_risk_mapping_rejects_aliases_and_coercion(raw: object):
    with pytest.raises(ValueError):
        risk_mode_from_manifest(raw)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        clip_policy_from_manifest(raw)  # type: ignore[arg-type]


def test_platform_facts_build_dynamic_profile():
    profile = build_strategy_risk_profile(
        strategy_id="alpha-one",
        declaration=RiskDeclaration(mode="dynamic", clip_policy="all_or_none"),
        policy_id="policy-default",
        policy_version="v3",
        resolved_dynamic_risk_budget_amount=Decimal("125.50"),
    )

    assert profile.risk_mode is RiskMode.DYNAMIC
    assert profile.clip_policy is ClipPolicy.ALL_OR_NONE
    assert profile.policy_id == "policy-default"
    assert profile.policy_version == "v3"
    assert profile.dynamic_risk_budget_amount == Decimal("125.50")


def test_guardrail_profile_cannot_receive_dynamic_budget():
    declaration = RiskDeclaration(mode="guardrail_only", clip_policy="auto")

    profile = build_strategy_risk_profile(
        strategy_id="alpha-one",
        declaration=declaration,
        policy_id="policy-default",
        policy_version="v3",
        resolved_dynamic_risk_budget_amount=None,
    )
    assert profile.risk_mode is RiskMode.GUARDRAIL_ONLY
    assert profile.dynamic_risk_budget_amount is None

    with pytest.raises(ValueError, match="cannot carry a dynamic risk budget"):
        build_strategy_risk_profile(
            strategy_id="alpha-one",
            declaration=declaration,
            policy_id="policy-default",
            policy_version="v3",
            resolved_dynamic_risk_budget_amount=Decimal("1"),
        )


def test_manifest_cannot_override_platform_risk_facts():
    text = manifest_text().replace(
        'clip_policy = "auto"',
        'clip_policy = "auto"\npolicy_id = "author-policy"',
    )

    with pytest.raises(BundleValidationError) as captured:
        parse_strategy_manifest(text.encode())

    assert captured.value.diagnostics[0].code == "INVALID_MANIFEST_FIELD"
    assert "policy_id" in captured.value.diagnostics[0].message


def test_public_strategy_sdk_exports_readonly_risk_types():
    assert RiskSnapshot.__dataclass_params__.frozen is True
    assert StrategyRiskProfile.__dataclass_params__.frozen is True
