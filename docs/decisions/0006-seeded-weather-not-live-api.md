# 0006 — Weather is a seeded scripted series, not a live API feed

**Status:** accepted · **Date:** 2026-10-02

## Context

`Initial-Plan.md` suggests a weather API (e.g. OpenWeatherMap) feeding live
conditions into the hard safety floor, so the fleet avoids deploying into severe
weather.

The safety floor is a published experimental result: "no bids above a wind-speed
threshold". Experiments must be reproducible — reruns may differ only in the
variable under test.

## Decision

`weather.py` produces a deterministic time series from the simulation seed. The
safety floor consumes it exactly as specified.

An optional one-shot fetch at initialisation may calibrate realistic parameter
ranges, snapshotted into the run config. Never a per-tick call.

## Alternatives rejected

- **Live per-tick API.** Makes a run non-reproducible, adds a network failure
  mode to live demos, and introduces rate limits into the tick loop.
- **Recorded real trace replayed from disk.** Reproducible and defensible, but a
  parameterised series gives direct control over *when* severe weather hits,
  which is what the safety-floor experiment actually needs.

## Consequences

- Any run reproduces exactly from its seed.
- Severe-weather onset is controllable, so the safety-floor experiment can place
  a storm at a chosen tick rather than waiting for one.
- The paper describes weather as a parameterised model. This is standard practice
  in simulation studies and costs nothing in credibility.
