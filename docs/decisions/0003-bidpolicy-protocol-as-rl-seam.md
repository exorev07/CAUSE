# 0003 — `BidPolicy` Protocol as the RL seam, with the safety floor outside it

**Status:** accepted · **Date:** 2026-10-02

## Context

The RL-learned bid policy is the project's core contribution but lands late
(Step 7). Everything before it needs a bid value. The risk is building an
auction coupled to a hand-written formula, then rewriting it under time pressure
in November.

Separately, `Initial-Plan.md` claims a "hard safety floor that sits below the RL
policy and cannot be overridden". A claim like that is only worth making in a
paper if the architecture enforces it.

## Decision

1. `bidding/policy.py` defines `BidPolicy(Protocol)` with
   `score(ctx) -> tuple[float, dict[str, float]]`. `FixedFormulaBidPolicy` and
   the later `LearnedBidPolicy` both implement it; `auction.py` depends only on
   the Protocol.
2. Both policies consume the same `features.encode(ctx)`, so the RL feature space
   is exercised for two months before PPO ever sees it.
3. Policies receive an `Observation`, **never** `SimState`. Comms constraints are
   later implemented by filtering what `build_observation()` puts in the
   `Observation` — no policy code changes.
4. `SafetyFloor` is checked in `auction.py` **before** any policy call.

## Alternatives rejected

- **A `use_rl` flag branching inside one bid function.** Two code paths drifting
  apart, and no clean baseline to compare against.
- **Safety as a post-filter on policy output.** The policy could still learn to
  propose unsafe bids; the guarantee would be procedural, not structural.
- **Per-drone world copies for decentralization.** Doubles the state
  representation immediately for a property that observation-filtering already
  provides.

## Consequences

- The RL phase adds one file and changes no call sites.
- The safety guarantee is structural: the policy is never consulted for a bid the
  floor forbids, so it cannot learn to override it. This is a defensible
  paragraph in the paper rather than an assertion.
- `FixedFormulaBidPolicy` is permanent, not scaffolding — it is baseline #2.
