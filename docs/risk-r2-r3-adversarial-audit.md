# R2/R3 Risk Adversarial Audit

Date: 2026-07-12

## Scope

This note records financial and transaction-logic counterexamples found while
R2 ledger and R3 Gate are under parallel development. It deliberately does not
cover localhost exposure, authentication, or hostile remote callers. The
counterexamples use offline objects only and never connect to an exchange.

The implementation is not yet wired into the authoritative order gateways, but
these cases must be closed before cutover.

## Critical Findings

### Sticky `HALTED` is bypassed by `guardrail_only`

Location: `liang/risk/sizing.py::_quantity_caps`

The Gate only converts the current evaluation's `hard_aggregation.reject` into
a zero quantity cap. The sticky disaster state lives in
`evaluation.next_state.disaster_state`, but that state is only indirectly
blocked by the dynamic-state cap, which is skipped for `guardrail_only`.

Confirmed counterexample: a `guardrail_only` strategy with a next state of
`HALTED` received `PASS` for quantity 5. This contradicts the target invariant
that no strategy mode can bypass disaster halt.

Required invariant: every risk-increasing order receives a zero hard cap while
the next disaster state is `HALTED`, independently of risk mode and current
metric recovery.

### Projected margin and open-order hard limits are not enforced

Location: `liang/risk/sizing.py::_quantity_caps`

The margin cap uses `available_balance * leverage`, but does not limit projected
initial margin to `max_margin_utilization_ratio`. The policy's
`max_open_orders` field is not read anywhere in the R3 Gate.

Confirmed counterexample: with current margin utilization at 79%, a normal hard
limit of 80%, and a disaster line of 95%, Gate approved an order that moved the
projected ratio to 99%.

Required invariant: final sizing must cap projected margin utilization before
reservation, and the same atomic boundary must include existing plus pending
open orders when enforcing `max_open_orders`.

### Protection coverage can be allocated repeatedly

Locations:

- `liang/risk/sizing.py::_quantity_caps`
- `liang/risk/ledger.py::reserve`

Each request receives the plan's complete `covered_quantity` as a fresh cap.
Neither Gate nor ledger records how much of a `protection_plan_id` is already
bound to active reservations or positions.

Confirmed counterexample: one active plan with covered quantity 5 was reused by
two orders; both received `PASS` for quantity 5, producing protected quantity 10
against coverage 5.

Required invariant: protection coverage is an atomically consumed resource.
Active reservations and positions must subtract from remaining coverage, and
replacement or failure must migrate affected risk before more protected size is
approved.

### R3 one-way `PositionSide.BOTH` is classified against the wrong leg

Location: `liang/risk/sizing.py::_classify_quantity`

The current classification only treats `BUY/LONG` and `SELL/SHORT` as increasing.
Every `BOTH` order falls through to `short_quantity` when calculating reducible
quantity.

Counterexamples:

- Existing short 10, `SELL BOTH 5`: this adds to the short in one-way mode, but
  Gate classifies it as reducing. It can bypass hard gates and dynamic budget
  reservation.
- Existing long 10, `SELL BOTH 5`: this is a legal reduction, but Gate classifies
  it as opening risk. A hard block can therefore prevent the account from
  reducing exposure.

Required invariant: for `BOTH`, BUY reduces an existing short before opening or
adding long; SELL reduces an existing long before opening or adding short.

### Position reconciliation and fill events are not order-independent

Locations:

- `liang/risk/ledger.py::reconcile_position_risk`
- `liang/risk/ledger.py::record_order_state`

Using one approved risk amount of 60 and one venue position snapshot of 60:

| Arrival order | Final position risk | Final gross notional |
| --- | ---: | ---: |
| order fill, then position snapshot | 60 | 600 |
| position snapshot, then order fill | 120 | 1200 |

Both streams describe the same economic facts. The ledger needs a common fill
watermark, venue sequence, or reconciliation boundary so a position snapshot
and its delayed order event cannot count the same fill twice.

Required invariant: permutations of causally equivalent venue facts converge to
the same balances and checkpoint fingerprint.

### A uniquely named stale position snapshot can erase confirmed exposure

The duplicate `source_version` check prevents applying the same version twice,
but it does not establish that versions are monotonically newer.

Counterexample:

1. Reserve risk 60.
2. Record a complete fill; account position risk becomes 60.
3. Apply a later-delivered old snapshot with a new string version and position
   risk 0.
4. Reserve another risk 60 against a limit of 100.

Result: ledger position risk is 0 and ledger used risk is 60, while confirmed
economic exposure is 120.

Required invariant: an authoritative position source must carry a comparable
monotonic sequence or snapshot watermark. A later receive timestamp cannot make
older source data authoritative.

### Direct ledger reservation does not enforce hard notional limits

Location: `liang/risk/ledger.py::reserve`

The ledger atomically checks dynamic risk room, but not
`hard_notional_limit_amount`. Two independently valid reservations of notional
600 are accepted against a hard notional limit of 1000, leaving gross notional
1200.

R3 currently calculates policy hard caps before calling the ledger, which closes
this only when every caller is forced through `RiskGate`. The ledger API remains
public and can still violate its own stored hard limit.

Required invariant: the final mutation boundary must atomically enforce every
limit represented in its balance record, or the lower-level mutation API must
not be externally reachable.

## High Findings

### Partial position reconciliation breaks cross-scope conservation

Location: `liang/risk/ledger.py::reconcile_position_risk`

A reconciliation needs at least one ACCOUNT, STRATEGY, and SYMBOL update, but it
does not need complete coverage and does not verify aggregate equality. Its
`source_version` is nevertheless consumed globally.

Confirmed counterexample: after reconciling only one strategy and then placing
a new reservation, account used risk was 60 while the two strategy budgets
totaled 120. Future account-level reservations can therefore be approved against
an understated aggregate.

Required invariant: an authoritative reconciliation must either cover every
owned child scope and conserve totals, or use explicitly scoped source versions
that cannot overwrite an account aggregate with partial data.

### Protection state is not part of reservation lifecycle accounting

The R2 reservation allocation decides whether risk is protected from the frozen
decision's `exposure_path`. It does not consume protection activation, failure,
replacement, or cancellation events.

On the direct ledger path, a fabricated protection id and mismatched capability
version were accepted; after the entry filled, position risk was 60 while
unprotected risk remained 0.

R3 validates an ACTIVE `ProtectionPlan` before sizing, but the reservation still
stays protected if that plan subsequently fails or is canceled.

Required invariant: loss of effective protection immediately migrates the
covered position risk into the unprotected balance or triggers the configured
failure action.

### Gate requests and decisions have no maximum age

Locations:

- `liang/risk/sizing.py::_validate_request`
- `liang/risk/ledger.py::_validate_decision_for_reserve`

The code rejects an intent that predates its snapshot, but accepts an intent or
reservation arbitrarily far after the snapshot. An approval was successfully
reserved 30 days after its source snapshot.

Required invariant: the final Gate checks current time against snapshot age and
rejects decisions from an older recovery epoch, account version, or policy
generation.

### Budget timestamps can move backward across reservations

Reservation event A at `T+100` followed by reservation event B at `T+50` advances
ledger sequence from 1 to 2 but moves the shared account budget timestamp back by
50 ms. Per-reservation monotonicity is insufficient for shared balances.

Required invariant: ledger sequence order and every affected shared budget's
`updated_at_ms` must be monotonic.

### Decimal default-context rounding can hide positive reserved risk

`RiskBudgetSnapshot.used_risk_amount` and several ledger additions use ambient
Decimal arithmetic rather than the module's explicit context.

Counterexample: current position risk and limit are both `1E+28`; reserving risk
`1` succeeds. The account stores reserved risk 1, but `used_risk_amount` still
rounds to `1E+28`, equal to the limit.

Required invariant: all monetary arithmetic uses one explicit precision and
rounding policy, and a positive delta can never disappear during a limit check.

## Durability Findings

### Checkpoint serialization is not an atomic ledger read

Location: `liang/risk/ledger_checkpoint.py::dumps_ledger_checkpoint`

The serializer obtains `events()` and `ledger_sequence` under separate lock
acquisitions. A reservation committed between those reads produces an envelope
whose declared sequence does not match its event count.

Confirmed counterexample: one interleaved reservation produced
`ledger_sequence=2` with one serialized event. The strict loader correctly
rejects that checkpoint, but the persistence path has already emitted unusable
recovery data.

Required invariant: source snapshot, event tuple, and sequence must be exported
under one ledger lock as a single immutable checkpoint view.

## Contract Consistency Findings

- A PASS decision can approve the full requested quantity while reducing
  approved notional and risk almost to zero. A request for quantity 6, notional
  600, and risk 60 was represented in the ledger as notional 1 and risk 1.
- `engine_order_id` is not globally unique in the ledger. The same id was
  accepted once for strategy alpha and once for strategy beta, although the
  snapshot order contract requires engine ids to be unique.
- A terminal cancel cannot absorb a late fill event. `CANCELED(0)` followed by a
  delayed `PARTIALLY_FILLED(1)` raises `RiskLedgerConflict`, leaving the ledger
  dependent on a separate position snapshot to discover the exposure.

## Missing Adversarial Tests

Add deterministic tests for:

1. `BOTH` BUY/SELL against flat, long, and short positions, including reversals.
2. Every permutation of reserve, partial fill, position snapshot, cancel, and
   delayed fill that represents the same final venue truth.
3. Comparable source sequence regression and duplicate delivery with different
   event ids.
4. Atomic dynamic-risk and hard-notional competition across threads.
5. Protection activation, replacement gap, cancellation, failure, and recovery.
6. Snapshot expiry, recovery-epoch change, and policy rollover between preflight
   and reservation.
7. Decimal values around context precision, quantity-step dust, and exact limit
   boundaries.
8. Checkpoint replay after every event prefix, compared with uninterrupted
   execution and all accepted event permutations.

## Verification Baseline

Before the R3 files appeared, the focused risk suite reported 58 passing tests.
Those tests did not cover the numerical counterexamples above. The latest full
suite was rerun while parallel R changes were still landing:

- Non-R suite: 762 passed, 1 skipped.
- Full suite: 845 passed, 2 failed, 1 skipped.
- `test_gate_decision_has_a_fixed_contract_vector`: expected
  `278b1fc45bfbec15b978e6f7b0e3ccc77fe3406cf1942a3dd08444af23a8a180`,
  actual `60cf514a7f9ec40fd8156081189de955cbbe087c5202966945ac8f823b6f0ef4`.
- `test_report_has_a_fixed_canonical_contract_vector`: expected
  `7841da27e071d570b51a434c489bc3de3b49a22db93a3eaa482fa7a3de9fad7d`,
  actual `74ed734d70b597fa88e81c631ca696bde8932b01ef22daa127fdb12681052982`.

The two failures are contract-vector drift inside the parallel R scope. They
must be resolved by deciding whether the serialization change is intentional;
the audit did not rewrite either golden hash.
