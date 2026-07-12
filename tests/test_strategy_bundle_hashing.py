from __future__ import annotations

from liang.strategy_bundles import compute_bundle_sha256


def test_bundle_hash_has_a_stable_golden_vector_and_ignores_mapping_order():
    first = {
        "strategy.py": b"def on_bar(ctx):\n    pass\n",
        "strategy.toml": b'id = "alpha"\n',
        "lib/signals.py": b"VALUE = 1\n",
    }
    second = dict(reversed(list(first.items())))

    assert compute_bundle_sha256(first) == compute_bundle_sha256(second)
    assert compute_bundle_sha256(first) == (
        "932a26ac75dc34fb36ff8967c0a456bfd0ce2c9789adaa42db05601995e14a7b"
    )


def test_bundle_hash_commits_paths_lengths_and_exact_bytes():
    base = {"strategy.py": b"pass\n", "strategy.toml": b"x = 1\n"}

    assert compute_bundle_sha256(base) != compute_bundle_sha256(
        {"strategy.py": b"pass\r\n", "strategy.toml": b"x = 1\n"}
    )
    assert compute_bundle_sha256(base) != compute_bundle_sha256(
        {"strategy.py": b"pass\n", "strategy.toml": b"x = 1 # comment\n"}
    )
    assert compute_bundle_sha256(base) != compute_bundle_sha256(
        {"entry.py": b"pass\n", "strategy.toml": b"x = 1\n"}
    )
