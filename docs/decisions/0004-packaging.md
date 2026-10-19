# 0004 — Packaging: one `pyproject.toml`, optional extras per phase

**Status:** accepted 2026-10-02; written up 2026-10-19 (the number was skipped
at the time and the decision lived only in `pyproject.toml`) · **Date:** 2026-10-02

## Context

`Initial-Plan.md` left packaging open. The backend, the experiment harness and
the RL code have very different dependency weights: the simulation needs only
numpy and the server stack, while PPO pulls in torch.

## Decision

- **One `pyproject.toml` at the repo root**, built with hatchling, packaging
  `backend/cause` as `cause`. Python ≥ 3.12.
- **Optional extras per phase**, so the core simulation stays light:
  `experiments` (pandas, matplotlib, pyyaml, scipy; Step 5), `rl` (gymnasium,
  stable-baselines3, torch, tensorboard; Step 7) and `dev` (pytest, ruff).
- Install with `pip install -e ".[dev,experiments]"` (README). The same
  manifest works with `uv`.

## Not carried out

The 2026-10-02 decision also named `uv` with a committed `uv.lock` for
reproducible RL numbers. No lockfile was ever committed, and the README
installs with pip. Every citable result is reproducible from its seed and
config, not from pinned dependency versions. Committing a lockfile before the
paper would pin the versions that produced them.

## Consequences

- Each phase's dependencies arrive with that phase, not before.
- `PYTHONPATH=backend` is still how the CLI and harness are run in
  development (CLAUDE.md, `docs/experiments.md`); the editable install makes it
  optional.
