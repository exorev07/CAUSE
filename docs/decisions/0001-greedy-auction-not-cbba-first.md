# 0001 — Build a greedy sealed-bid auction before CBBA

**Status:** accepted · **Date:** 2026-10-02

## Context

The original plan specified "CBBA-style bidding with bundle bids". Full CBBA
needs three things the first milestone does not: bundle construction with
marginal-gain insertion, a consensus phase over a comms graph, and
conflict-resolution tables keyed on timestamps and winning-bid vectors.

The evaluation section of the same document independently requires a
**static-weight fixed-formula** baseline as comparison #2.

## Decision

Implement a single-round sealed-bid auction with greedy conflict resolution
first, named `GreedyAuction` in code. All drones score all open tasks; the
highest bid wins; winner and task are removed; repeat.

Full CBBA (bundles + consensus) arrives in Step 6 as `CBBAAuction` behind the
same interface.

## Alternatives rejected

- **CBBA from the start.** Multi-week subsystem before anything is observable on
  screen, and its consensus phase is meaningless until the comms layer exists.
- **Hungarian / optimal centralized assignment.** Mathematically cleaner but
  contradicts the project's decentralization premise. *Later evidence
  (2026-10-18, Finding 34):* built as a reference resolver and measured, it
  adds nothing on the same bids (±3%, 7/8 cells n.s.), because per-tick
  rounds almost never offer a matching choice. Rejecting it cost nothing.

## Consequences

- The greedy auction is not a throwaway: it *is* required baseline #2, so the
  work counts twice.
- Greedy assignment is not globally optimal. That is acceptable and worth stating
  in the paper — it is the realistic decentralized-market behaviour being studied.
- The name `GreedyAuction` is deliberate. Nothing in the codebase may imply CBBA
  exists before Step 6. *Later (2026-10-20, ADR 0017):* CBBA bundles landed as
  `auction.resolve_bundles` (resolvers `cbba`, `cbba_firm`), off by default.
  Greedy stays the default auction.
