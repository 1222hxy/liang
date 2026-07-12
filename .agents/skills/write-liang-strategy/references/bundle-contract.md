# Strategy Bundle Contract

Use one directory per strategy:

```text
strategies/<bundle-dir>/
|-- strategy.toml
|-- strategy.py
|-- lib/
|   `-- *.py
|-- tests/
|   `-- test_*.py
`-- fixtures/
```

`strategy.toml`, `strategy.py`, and at least one `tests/test_*.py` are required. `lib/` and `fixtures/` are optional. Runtime hashing includes exact bytes for `strategy.toml`, `strategy.py`, and `lib/**/*.py`; tests, fixtures, mtimes, and the directory name do not affect the code hash.

Do not add runtime data files, dependencies, symlinks, junctions, nested Bundles, caches, logs, or virtual environments. The manifest `id` is the stable identity; the directory is only a location.

## Manifest v1

Use these exact top-level fields:

```toml
schema = "liang.strategy-bundle"
schema_version = 1
id = "lowercase-stable-id"
name = "Human Name"
description = "Short causal strategy description."
interface = "ctx-v1"

[market]
supported = ["spot", "futures"]
default = "spot"

[timeframes]
supported = ["15m", "1h"]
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
```

Rules:

- Use an `id` matching `^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$` and never reuse an ID for a different strategy.
- Use only `spot` and `futures`; never name an exchange in the manifest.
- Make each default a member of its `supported` list.
- Use canonical timeframes and uppercase, unique symbols.
- When `universe.configurable = false`, runs must use the exact default universe.
- Keep user-tunable strategy values under `[parameters.<name>]`; do not duplicate task-level market, timeframe, or universe there.
- Reject unknown fields. Do not add dependencies, secrets, paths, executable expressions, Live settings, or platform risk fields.

## Parameters

Every parameter needs `type`, `title`, and `default`. Names match `^[a-z][a-z0-9_]{0,63}$`.

```toml
[parameters.lookback]
type = "integer"
title = "Lookback"
default = 20
minimum = 2
maximum = 200
step = 1

[parameters.fraction]
type = "number"
title = "Target fraction"
default = 0.25
minimum = 0.0
maximum = 1.0
step = 0.05

[parameters.enabled]
type = "boolean"
title = "Enable entries"
default = true

[parameters.label]
type = "string"
title = "Label"
default = "alpha"
min_length = 1
max_length = 20

[parameters.signal_mode]
type = "enum"
title = "Signal mode"
default = "close"
choices = ["close", "confirmed"]
```

Use only finite values. Do not rely on implicit string/number or bool/integer coercion. At runtime, `ctx.params` contains defaults merged with validated overrides and is deeply read-only.
