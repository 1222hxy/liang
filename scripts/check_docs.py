"""Check the stable Liang documentation entry points for common drift."""

from __future__ import annotations

from pathlib import Path
import re
import sys
import tomllib
from urllib.parse import unquote


ROOT = Path(__file__).resolve().parents[1]

ACTIVE_DOCS = (
    Path("README.md"),
    Path("CLAUDE.md"),
    Path("frontend/README.md"),
    Path("docs/README.md"),
    Path("docs/runtime-boundaries.md"),
    Path("docs/runtime-matching-engine.md"),
    Path("docs/ctx/README.md"),
    Path("docs/system-design/README.md"),
    Path("docs/system-design/00-overview.md"),
    Path("docs/system-design/01-backend.md"),
    Path("docs/system-design/02-backtest.md"),
    Path("docs/system-design/03-frontend.md"),
    Path("docs/system-design/04-orchestration.md"),
    Path("docs/system-design/05-conventions.md"),
    Path("docs/system-design/06-playbooks.md"),
)

LINK_DOCS = ACTIVE_DOCS + (
    Path("docs/system-design/14-runtime-platform-transition.md"),
    Path("docs/backend-capability-inventory.md"),
    Path("docs/binance_interface_coverage.md"),
    Path("docs/l1-observed-data-and-matching.md"),
    Path("docs/l1-realtime-trading-capability-roadmap.md"),
    Path("docs/基于风险的风控系统模型设计报告.md"),
    Path("docs/ctx/01-design-principles.md"),
    Path("docs/ctx/02-strategy-lifecycle.md"),
    Path("docs/ctx/03-data-api.md"),
    Path("docs/ctx/04-account-and-positions.md"),
    Path("docs/ctx/05-orders-and-risk.md"),
    Path("docs/ctx/06-scheduling-and-state.md"),
    Path("docs/ctx/07-backtest-demo-live-consistency.md"),
    Path("docs/ctx/08-examples.md"),
    Path("docs/ctx/09-roadmap.md"),
    Path("docs/ctx/10-current-contract-implementation.md"),
    Path("docs/ctx/11-delivery-plan-funding-to-contract-closure.md"),
    Path("docs/ctx/12-delivery-plan-research-workbench-completion.md"),
    Path("docs/ctx/13-quant-console-workbench-remediation-plan.md"),
    Path("docs/ctx/14-local-strategy-workflow-delivery-plan.md"),
    Path("docs/ctx/15-bar-warehouse-and-collector.md"),
    Path("docs/ctx/16-quick-test-playground-and-progress.md"),
    Path("docs/ctx/17-risk-system-convergence-roadmap.md"),
    Path("docs/ctx/18-risk-contract-r0.md"),
    Path("docs/ctx/19-risk-kernel-r1.md"),
    Path("docs/ctx/20-risk-ledger-r2.md"),
    Path("docs/ctx/21-strategy-bundle-contract-and-roadmap.md"),
    Path("docs/ctx/22-risk-gate-r3.md"),
    Path("docs/ctx/23-risk-strategy-api-r4.md"),
    Path("docs/ctx/24-risk-product-evidence-r5.md"),
    Path("docs/ctx/25-risk-backend-parity-r6-progress.md"),
    Path("docs/ctx/26-risk-cutover-and-live-readiness-r7-r8.md"),
    Path("docs/system-design/08-backtest-validation-suite.md"),
    Path("docs/system-design/11-multi-symbol-runtime.md"),
    Path("docs/system-design/12-quant-console-frontend.md"),
    Path("docs/system-design/13-risk-system-target-architecture.md"),
)

HISTORICAL_DOCS = (
    Path("docs/system-design/14-runtime-platform-transition.md"),
    Path("docs/backtest-backend-hardening.md"),
    Path("docs/backtest-ui-architecture.md"),
    Path("docs/strategy-engine-implementation-plan.md"),
    Path("docs/Bar级虚拟流动性模型设计.md"),
    Path("docs/deep-research-report-策略.md"),
    Path("docs/聚宽.md"),
    Path("docs/system-design/07-futures-strategy-framework.md"),
    Path("docs/system-design/09-futures-contract-ui.md"),
    Path("docs/system-design/09-futures-frontend-design.md"),
    Path("docs/system-design/09-futures-trading-page-analysis.md"),
    Path("docs/system-design/09-gap-analysis.md"),
    Path("docs/system-design/09-spot-trading-page-analysis.md"),
    Path("docs/system-design/09-strategy-engine-gap-roadmap.md"),
    Path("docs/system-design/10-futures-frontend-remediation.md"),
)

MARKDOWN_LINK = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")


def _read(relative: Path) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def _check_required_files(errors: list[str]) -> None:
    for relative in (*LINK_DOCS, *HISTORICAL_DOCS):
        if not (ROOT / relative).is_file():
            errors.append(f"missing required documentation file: {relative.as_posix()}")


def _check_links(errors: list[str]) -> int:
    checked = 0
    for relative in LINK_DOCS:
        source = ROOT / relative
        for raw_target in MARKDOWN_LINK.findall(_read(relative)):
            target = raw_target.strip().split(maxsplit=1)[0].strip("<>")
            if not target or target.startswith(("#", "/", "http://", "https://", "mailto:")):
                continue
            path_text = unquote(target.split("#", 1)[0].split("?", 1)[0])
            if not path_text:
                continue
            checked += 1
            resolved = (source.parent / path_text).resolve()
            try:
                resolved.relative_to(ROOT)
            except ValueError:
                errors.append(f"link escapes repository: {relative.as_posix()} -> {target}")
                continue
            if not resolved.exists():
                errors.append(f"broken link: {relative.as_posix()} -> {target}")
    return checked


def _check_historical_labels(errors: list[str]) -> None:
    for relative in HISTORICAL_DOCS:
        head = "\n".join(_read(relative).splitlines()[:12]).lower()
        if not any(label in head for label in ("历史", "研究原稿", "研究对话原稿", "historical")):
            errors.append(f"historical document lacks a top-level warning: {relative.as_posix()}")


def _check_stale_active_claims(errors: list[str]) -> None:
    forbidden = {
        "frontend/src/App.vue": "the active product frontend is React",
        "frontend/src/api.js": "the active API client lives under frontend/src/lib/api",
        "前端 (Vue3": "the active product frontend is React",
        "前端是 Vue": "the active product frontend is React",
        "尚无 checkpoint": "the bar runtime now supports checkpoint/resume",
        "7586": "the configured frontend port is 7584",
    }
    for relative in ACTIVE_DOCS:
        text = _read(relative)
        for token, reason in forbidden.items():
            if token in text:
                errors.append(f"stale active claim in {relative.as_posix()}: {token!r} ({reason})")


def _check_config_ports(errors: list[str]) -> None:
    with (ROOT / "config.toml").open("rb") as handle:
        config = tomllib.load(handle)
    expected = {
        "backend": int(config["backend"]["port"]),
        "collector": int(config["collector"]["port"]),
        "frontend": int(config["frontend"]["port"]),
    }
    for relative in (
        Path("README.md"),
        Path("CLAUDE.md"),
        Path("docs/system-design/00-overview.md"),
        Path("docs/system-design/04-orchestration.md"),
    ):
        text = _read(relative)
        for service, port in expected.items():
            if str(port) not in text:
                errors.append(
                    f"{relative.as_posix()} does not mention configured {service} port {port}"
                )


def main() -> int:
    errors: list[str] = []
    _check_required_files(errors)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1

    checked_links = _check_links(errors)
    _check_historical_labels(errors)
    _check_stale_active_claims(errors)
    _check_config_ports(errors)

    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1

    print(
        f"Documentation check passed: {len(LINK_DOCS)} current/link files, "
        f"{len(HISTORICAL_DOCS)} historical labels, {checked_links} local links."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
